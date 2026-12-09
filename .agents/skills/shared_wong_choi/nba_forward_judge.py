"""Post-seal NBA family adjudication; outcomes are inaccessible during blind collection."""
from __future__ import annotations

import calendar
import fcntl
import json
import math
import os
import sys
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import nba_registered_forward as forward
from nba_forward_statistics import paired_logloss, market_comparison
from holm import holm

KEY = ('date', 'game', 'player', 'market', 'line', 'side')


def verified_sample(arm, path, roots):
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise ValueError('sample_unavailable')
    seal = json.loads(path.read_bytes())
    if seal.get('arm_id') != arm['manifest']['arm_id'] or seal.get('manifest_sha256') != arm['manifest_sha256']:
        raise ValueError('sample_manifest_mismatch')
    samples = seal['samples']
    cutoff = date.fromisoformat(seal['cutoff_date'])
    if cutoff > date.fromisoformat(arm['manifest']['dsl']['end_date']) or not samples:
        raise ValueError('invalid_cutoff')
    keys = [tuple(row[k] for k in KEY) for row in samples]
    if len(set(keys)) != len(keys) or any(date.fromisoformat(row['date']) > cutoff for row in samples):
        raise ValueError('invalid_sample_keys')
    counts = forward.forward_counts(arm, samples)
    if counts != seal['counts'] or counts['cutoff'] != cutoff.isoformat() or counts['legs_at_cutoff'] != len(samples):
        raise ValueError('invalid_sample_counts')
    rebuilt, source = forward.collect(arm, roots)
    if source['offline']:
        raise ValueError('witness_offline')
    found = {tuple(row[k] for k in KEY): row for row in rebuilt if row['date'] <= cutoff.isoformat()}
    if len(found) != len(samples) or any(found.get(key) != row for key, row in zip(keys, samples)):
        raise ValueError('snapshot_mismatch')
    return seal


def ledger_rows(samples, root=None, *, cutoff_date=None):
    """Read only sealed dates; use ledger's established keys and price selection."""
    nba = Path(__file__).resolve().parents[1] / 'nba' / 'nba_daily_auto'
    if str(nba) not in sys.path:
        sys.path.insert(0, str(nba))
    import nba_market_ledger as ledger
    root = root or ledger.ledger_root()
    output = {}
    keys = {tuple(row[k] for k in KEY) for row in samples}
    deadline = date.fromisoformat(cutoff_date) + timedelta(days=7) if cutoff_date else None
    for day in sorted({r['date'] for r in samples}):
        rows = ledger.read_rows(root, day)
        excluded = ledger.no_prediction_exclusions(rows)
        settlements, prices = {}, {}
        for row in rows:
            if ledger._excluded(row, excluded):
                continue
            key = ledger._leg_key(row)
            if key not in keys:
                continue
            if row.get('row_type') == 'settlement':
                try:
                    at = datetime.fromisoformat(row['settled_at'].replace('Z', '+00:00'))
                    if at.utcoffset() is None or (deadline and at.astimezone(ZoneInfo('Australia/Sydney')).date() > deadline):
                        continue
                except (KeyError, ValueError, TypeError, OverflowError, AttributeError):
                    continue  # missing or malformed settled_at = not settled
                if key in settlements and settlements[key] != row:
                    raise ValueError('conflicting_settlement')
                settlements[key] = row
            elif row.get('row_type') == 'price_obs' and ledger._pre_tip(row):
                prices.setdefault(key, []).append(row)
        for sample in (r for r in samples if r['date'] == day):
            key = tuple(sample[k] for k in KEY)
            result = settlements.get(key)
            observations = sorted(prices.get(key, []), key=lambda r: r['captured_at'])
            two_way = [r for r in observations if r.get('price_source') == 'ou_two_way' and r.get('complement_price')]
            ordinary = [r for r in observations if r.get('price_source') != 'ou_two_way']
            close = two_way[-1] if two_way else (ordinary[-1] if ordinary and ordinary[-1].get('complement_price') else None)
            market = None
            if close:
                try:
                    market = ledger.devig_two_way_proportional(close['price'], close['complement_price'])
                except (ValueError, TypeError, ZeroDivisionError):
                    pass
            output[key] = {'settlement': result, 'market_devig_close': market}
    return output


def evaluate_sealed(arm, path, roots, *, today, ledger_root=None):
    seal = verified_sample(arm, path, roots)
    linked = ledger_rows(seal['samples'], ledger_root, cutoff_date=seal['cutoff_date'])
    settled, void, missing = [], 0, 0
    for row in seal['samples']:
        link = linked.get(tuple(row[k] for k in KEY), {})
        result = link.get('settlement') or {}
        outcome, y = result.get('outcome'), result.get('y')
        if outcome == 'void' and y is None:
            void += 1
        elif (outcome, y) in (('hit', 1), ('miss', 0)) and type(y) is int:
            settled.append({**row, 'y': y, 'market_devig_close': link.get('market_devig_close')})
        else:
            missing += 1
    days = len({row['date'] for row in settled})
    counts = {'sealed': len(seal['samples']), 'void': void, 'unsettled': missing, 'settled': len(settled), 'settled_days': days}
    if missing:
        expired = today > date.fromisoformat(seal['cutoff_date']) + timedelta(days=7)
        return {'state': 'undetermined' if expired else 'waiting', 'reason': 'unsettled', 'counts': counts}
    if len(settled) < 2885 or days < 30:
        return {'state': 'undetermined', 'reason': 'insufficient_nonvoid_sample', 'counts': counts}
    return {'state': 'evaluated', 'counts': counts, 'statistics': paired_logloss(settled),
            'market': market_comparison(settled)}


def family_statistics(family, evaluations):
    m = len(family['members'])
    if not m or len(evaluations) > m or family.get('alpha') != 0.05 or family.get('correction') != 'holm':
        raise ValueError('invalid_family')
    p = {}
    for aid, ev in evaluations.items():
        if not isinstance(aid, str) or aid.startswith('~'):
            raise ValueError('invalid_arm_id')
        value = (ev.get('statistics') or {}).get('p_dlogloss_ge0_boot')
        p[aid] = float(value) if type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 1 else 1.0
    p.update({f'~missing-{i}': 1.0 for i in range(m - len(p))})
    adjusted = holm(p)
    return {aid: adjusted[aid] for aid in evaluations}


def apply_family_statistics(family, evaluations):
    adjusted = family_statistics(family, evaluations)
    for aid, ev in evaluations.items():
        ev['holm'] = adjusted[aid]
        if ev['state'] == 'evaluated':
            passed = ev['statistics']['delta_logloss'] < 0 and adjusted[aid]['reject']
            ev['verdict'] = 'PASS' if passed else 'NO_PASS'
            ev['reason'] = 'paper_improvement_kelvin_decides' if passed else 'insufficient_evidence'
        else:
            ev['verdict'] = 'UNDETERMINED'
    return evaluations


def judge_family(family_id, root, roots, *, today=None, ledger_root=None):
    import learning_registry as registry
    from learning_snapshot_observer import fixed_observations, unchanged_observations, WitnessOffline, WitnessChanged
    if not registry.SAFE.fullmatch(family_id):
        raise ValueError('invalid family id')
    root = Path(root)
    folder = root / 'learning' / 'forward' / 'nba'
    folder.mkdir(parents=True, exist_ok=True)
    path, lockpath = folder / (family_id + '.verdict.json'), folder / (family_id + '.judge.lock')
    if path.is_symlink() or lockpath.is_symlink():
        raise ValueError('symlink rejected')
    today = date.fromisoformat(today) if isinstance(today, str) else (today or datetime.now(ZoneInfo('Australia/Sydney')).date())
    try:
        with lockpath.open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if path.is_symlink():
                raise ValueError('symlink rejected')
            if path.exists():
                return json.loads(path.read_text())
            with fixed_observations():
                closure = registry.read_family_closure(root, family_id)
                chain = closure['members'] if closure else registry.family_members(root, family_id)
                arms, rejected, error = forward.registered(root)
                if error:
                    return {'state': 'registry_error', 'error': error}
                members = {aid: arms[aid] for aid in chain if aid in arms and arms[aid]['manifest'].get('family_id') == family_id}
                if not members:
                    return {'state': 'registry_error', 'error': 'no valid family members'}
                family = next(iter(members.values()))['family']
                if any(a['family'] != family for a in members.values()) or len(chain) > len(family['members']):
                    return {'state': 'registry_error', 'error': 'inconsistent family'}
                year, q = int(family['quarter'][:4]), int(family['quarter'][-1]); month = q * 3
                if today < date(year, month, calendar.monthrange(year, month)[1]):
                    return {'state': 'waiting_family', 'waiting_for': ['quarter_end']}
                for aid, arm in members.items():
                    state = forward.resolve_arm(arm, folder, roots, today=today)
                    if state['state'] not in ('ready', 'expired'):
                        return {'state': 'waiting_family', 'waiting_for': [aid], 'detail': state}
                if closure is None:
                    with unchanged_observations():
                        closure = registry.close_family(root, family_id, expect_members=chain)
                    if closure is None:
                        return {'state': 'waiting_family', 'waiting_for': ['registrations_changed']}
                evaluations = {}
                for aid, arm in members.items():
                    sample = folder / (aid + '.sample.json')
                    if not sample.exists():
                        evaluations[aid] = {'state': 'undetermined', 'reason': 'expired_missing_sample'}
                        continue
                    try:
                        ev = evaluate_sealed(arm, sample, roots, today=today, ledger_root=ledger_root)
                    except (OSError, ValueError, KeyError, TypeError) as exc:
                        return {'state': 'pending', 'arm_id': aid, 'reason': 'data_unavailable', 'detail': str(exc)}
                    if ev['state'] == 'waiting':
                        return {'state': 'waiting_settlement', 'arm_id': aid, 'detail': ev}
                    evaluations[aid] = ev
                apply_family_statistics(family, evaluations)
                result = {'state': 'evaluated', 'family_id': family_id, 'family_sha256': family['sha256'],
                          'closure': closure, 'rejected': rejected, 'evaluations': evaluations}
                with unchanged_observations():
                    fd, tmp = tempfile.mkstemp(dir=folder, prefix='.' + family_id, suffix='.tmp')
                    try:
                        with os.fdopen(fd, 'w', encoding='utf-8') as fh:
                            json.dump(result, fh, ensure_ascii=False, sort_keys=True, allow_nan=False)
                            fh.write('\n'); fh.flush(); os.fsync(fh.fileno())
                        os.replace(tmp, path); registry.fsync_dir(folder)
                    finally:
                        if os.path.exists(tmp):
                            os.unlink(tmp)
                return result
    except (WitnessOffline, WitnessChanged) as exc:
        return {'state': 'paused', 'reason': str(exc)}
