"""Read-only AU Benter shadow preview, separate from the sealed evidence."""
from __future__ import annotations

import json
import hashlib
import os
import re
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import au_benter_stage2 as b
import au_early_prices
from au_bsp import LOG_ROOT
from au_racing_engine.market_reference import places_paid

SYD = ZoneInfo('Australia/Sydney')


def cache_key(day):
    # Hash the actual calculation code as well as the published arm versions.
    files = (Path(__file__), Path(b.__file__), Path(b.model_probability.__file__))
    digest = hashlib.sha256()
    for path in files:
        digest.update(path.read_bytes())
    epoch = b.model_probability.au_model_epoch()
    if not epoch:
        raise RuntimeError('model epoch unavailable')
    return {'day': day, 'code_version': digest.hexdigest(),
            'golden': b.model_probability.model_id('au'), 'model_epoch': epoch}


def collect_prior(root, day):
    history, _ = b.model_probability.collect('au', root, until=day, fail_offline=True)
    prior = [r for r in history if r['date'] < day]
    return b.model_probability.current_model_races(prior, 'au', b.model_probability.model_id('au'),
                                                    b.model_probability.au_model_epoch())


def atomic_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix='.benter-preview-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as fh:
            json.dump(payload, fh, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
            fh.write('\n')
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def cache_path(root, day):
    return root / f'AU_Benter_Preview_Calibration_{day}.json'


def read_cache(root, day):
    try:
        value = json.loads(cache_path(root, day).read_text(encoding='utf-8'))
        if value['key'] == cache_key(day) and isinstance(value['prior'], list) and value['prior']:
            for race in value['prior']:
                if 'model_ids' in race:
                    race['model_ids'] = set(race['model_ids'])
            return value['prior']
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        pass
    return None


def build_cache(root, day):
    key = cache_key(day)
    prior = collect_prior(root, day)
    if not prior:
        raise RuntimeError('empty calibration history')
    if key != cache_key(day):
        raise RuntimeError('calibration code or golden changed during collection')
    serializable = [{**race, 'model_ids': sorted(race['model_ids'], key=str)}
                    if 'model_ids' in race else race for race in prior]
    atomic_json(cache_path(root, day), {'key': key, 'prior': serializable})


def cache_supervisor(root, day, timeout=180):
    import fcntl
    import subprocess
    import sys
    root.mkdir(parents=True, exist_ok=True)
    with (root / f'.benter-preview-calibration-{day}.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        if read_cache(root, day) is not None:
            return
        try:
            subprocess.run([sys.executable, __file__, '--build-cache', str(root), day],
                           timeout=timeout, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        except (subprocess.TimeoutExpired, subprocess.CalledProcessError, OSError) as exc:
            # Timeout cannot establish whether the archive is offline: report it explicitly.
            detail = '外置快照讀取逾時，離線狀態未確認' if isinstance(exc, subprocess.TimeoutExpired) else str(exc)
            if isinstance(exc, subprocess.CalledProcessError) and exc.stderr:
                detail += ': ' + exc.stderr.decode('utf-8', errors='replace')[-2000:]
            atomic_json(root / 'AU_Benter_Preview_Calibration_Status.json',
                        {'day': day, 'status': 'calibration_failed', 'detail': detail, 'at': datetime.now(SYD).isoformat()})
        else:
            atomic_json(root / 'AU_Benter_Preview_Calibration_Status.json',
                        {'day': day, 'status': 'ready', 'at': datetime.now(SYD).isoformat()})


def _meeting_snapshot_pool(core, meeting: Path, now: datetime):
    """Collect valid non-symlink prediction snapshots created no later than `now`."""
    from wongchoi_paths import prediction_snapshot_dir

    disk_pool: dict[Path, tuple[datetime, dict]] = {}
    dirs = ([prediction_snapshot_dir(meeting, n) for n in getattr(core, 'SNAPSHOT_DIRS', ())]
            or [prediction_snapshot_dir(meeting)])
    for snap_root in dirs:
        if snap_root.is_symlink() or not snap_root.is_dir():
            continue
        for manifest in snap_root.glob('*/manifest.json'):
            if manifest.is_symlink() or manifest.parent.is_symlink():
                continue
            try:
                created = b._time(json.loads(manifest.read_text(encoding='utf-8'))['created_at'])
                if created.tzinfo is None or created.utcoffset() is None or created > now:
                    continue
                if (not list(manifest.parent.glob('Race_*_Auto_Scoring.csv'))
                        and not (manifest.parent / 'Meeting_Auto_Scoring.csv').is_file()):
                    continue
                resolved = manifest.parent.resolve()
                if resolved in disk_pool:
                    continue
                disk_pool[resolved] = (created, core.load_prediction_rows(manifest.parent, 'au'))
            except (OSError, ValueError, KeyError, TypeError):
                continue
    pool = dict(disk_pool)
    base_snap, base_created, base_cutoff = core.select_prerace_snapshot(meeting, 'au')
    if base_snap is not None and base_created is not None and base_created <= now:
        resolved = Path(base_snap).resolve()
        if resolved not in pool:
            try:
                pool[resolved] = (base_created, core.load_prediction_rows(Path(base_snap), 'au'))
            except (OSError, ValueError, TypeError):
                pass
    return pool, disk_pool, base_cutoff


def _select_race_snapshot(pool: dict, race: int, max_created: datetime, *, strict_lt: datetime | None = None):
    """Return latest unique (created, rows) containing `race` within its cutoff."""
    candidates = []
    for snap_path, (created, races_map) in pool.items():
        if race not in races_map or created > max_created:
            continue
        if strict_lt is not None and created >= strict_lt:
            continue
        candidates.append((created, snap_path, races_map[race]))
    if not candidates:
        return None
    latest = max(c[0] for c in candidates)
    chosen = [c for c in candidates if c[0] == latest]
    if len(chosen) != 1:
        return None
    return chosen[0][0], chosen[0][2]


def build_preview(now, *, data_root=None, log_root=None, prior=None):
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError('timezone required')
    day = now.astimezone(SYD).date().isoformat()
    root = Path(data_root) if data_root is not None else b.model_probability.default_root('au')
    logs = Path(log_root) if log_root is not None else LOG_ROOT
    if prior is None:
        prior = collect_prior(root, day)
    context = {'day': day, 'prior': prior,
               'model_version': b.model_probability.model_id('au'),
               'params': b.model_probability.params_before(prior, day, 'au', warmup=20),
               'predictions': b._read_rows(root / 'AU_Benter_Stage2.jsonl'),
               'results': b._read_rows(root / 'AU_Benter_Stage2_Results.jsonl'), 'log_root': logs}
    core = b.model_probability._core()
    try:
        with (logs / day / 'catalogue.jsonl').open(encoding='utf-8') as fh:
            catalogues = [json.loads(line) for line in fh if line.strip()]
    except (OSError, ValueError):
        return {'day': day, 'generated_at': now.isoformat(), 'label': 'Betfair 資料未到',
                'status': 'betfair_unavailable', 'unavailable_arms': ['bf_t10', 'bf_place_t10'], 'races': []}
    try:
        with (logs / day / 'snapshots.jsonl').open('rb'):
            betfair_unavailable = False
    except OSError:
        betfair_unavailable = True
    output = []
    for meeting in sorted(root.glob(f'{day}*')):
        if meeting.is_symlink() or not meeting.is_dir():
            continue
        # Never follow an offload marker or a snapshot directory symlink in preview.
        from wongchoi_paths import snapshot_offload_marker
        markers = [snapshot_offload_marker(meeting, n) for n in getattr(core, 'SNAPSHOT_DIRS', ())] or [snapshot_offload_marker(meeting)]
        if any(m.exists() or m.with_name(m.name.split('.offloaded')[0]).is_symlink() for m in markers):
            continue
        pool, disk_pool, base_cutoff = _meeting_snapshot_pool(core, meeting, now)
        if not pool:
            continue
        all_races = sorted({race for _created, races_map in pool.values() for race in races_map})
        early_path = meeting / 'Odds.json'
        try:
            sb_evidence = b.load_sb_evidence(early_path) if not early_path.is_symlink() and early_path.is_file() else None
        except (OSError, ValueError, TypeError):
            sb_evidence = None
        venue = re.sub(r'\s+Race\s+\d+.*$', '', meeting.name[11:], flags=re.I)
        for race in all_races:
            start = b.sb_race_start(catalogues, day, venue, race)
            if start is None or now >= start:
                continue  # 冇唯一開跑時間就唔預覽，免得截點退返 now（Astra r3）
            effective_cutoff = min(now, start - timedelta(minutes=10))
            bf_selected = _select_race_snapshot(pool, race, effective_cutoff)
            if bf_selected is None:
                continue
            created, rows = bf_selected
            if (len(rows) < 2 or any(x.get('ability_score') is None or not x.get('horse_name') for x in rows)
                    or len({x['horse_name'] for x in rows}) != len(rows)
                    or len({x['horse_no'] for x in rows}) != len(rows)):
                continue
            for arm in ('bf_t10', 'bf_place_t10', 'sb_place_early', 'sb_early'):
                if betfair_unavailable and arm in ('bf_t10', 'bf_place_t10'):
                    continue
                arm_rows, arm_created = rows, created
                if arm in ('sb_early', 'sb_place_early'):
                    selected_quote = b.select_sb_quote(sb_evidence, race_start=start, meeting_day=day, now=now) if sb_evidence else None
                    if not selected_quote:
                        continue
                    sb_cutoff = base_cutoff if base_cutoff is not None else effective_cutoff
                    selected = b.select_sb_scoring_snapshot(core, meeting, selected_quote['captured_at'], sb_cutoff)
                    if selected is not None and race in selected[2]:
                        _, arm_created, sb_races = selected
                        arm_rows = sb_races[race]
                    elif selected is not None:
                        fallback = _select_race_snapshot(
                            disk_pool, race, min(selected_quote['captured_at'], effective_cutoff),
                            strict_lt=base_cutoff,
                        )
                        if fallback is None:
                            continue
                        arm_created, arm_rows = fallback
                    else:
                        continue
                    if arm_created > effective_cutoff or not b.valid_scoring_rows(arm_rows):
                        continue
                computed = b.compute_stage2(arm, context, {'rows': arm_rows, 'number': race,
                                            'venue': venue, 'created': arm_created,
                                            'sb_evidence': sb_evidence, 'race_start': start,
                                            'now': now}, effective_cutoff)
                quote = computed['source']
                pi = computed.get('pi')
                k = computed.get('k') or (places_paid(len(arm_rows)) if arm in ('bf_place_t10', 'sb_place_early') else None)
                valid = bool(pi)
                f = computed.get('f')
                if f is None and not pi:
                    abilities = {x['horse_name']: float(x['ability_score']) for x in arm_rows}
                    if arm in ('bf_t10', 'sb_early'):
                        f = b.fundamental_probs(abilities, context['params'], day)
                    elif k in (2, 3):
                        params = (b.model_probability.top2_params_before(prior, day, 'au', warmup=20)
                                  if k == 2 else context['params'])
                        if params.get('status') == 'ok' and params.get('fit_until') and params['fit_until'] < day:
                            values = list(abilities.values())
                            probs = (b.model_probability.top2_probs(values, params) if k == 2
                                     else b.model_probability.top3_probs(values, params, 'au'))
                            f = dict(zip(abilities, map(float, probs)))
                # The market remains displayable even during calibration warmup.
                p = computed.get('p')
                if pi and computed is None:
                    p = None
                output.append({'meeting': meeting.name, 'race': race, 'arm': arm,
                               'quote_at': (datetime.fromtimestamp(quote['ts'] / 1000, SYD).isoformat() if valid and 'ts' in quote else quote.get('captured_at') if valid else None),
                               'locked': (bool(start and now >= start - timedelta(minutes=10))
                                          or (arm in ('sb_early', 'sb_place_early') and not au_early_prices.before_cutoff(now, day))),
                               'k': k, 'warmup': computed['coefficients']['version'] if computed.get('coefficients') else 'calibration_insufficient',
                               'runners': [{'no': x['horse_no'], 'name': x['horse_name'],
                                            'f': f.get(x['horse_name']) if f else None,
                                            'pi': pi.get(x['horse_name']) if pi else None,
                                            'p': p.get(x['horse_name']) if p else None} for x in arm_rows]})
    return {'day': day, 'generated_at': now.isoformat(), 'label': 'Shadow・未驗證', 'races': output,
            'unavailable_arms': ['bf_t10', 'bf_place_t10'] if betfair_unavailable else []}


def trigger_kv_flush():
    try:
        from benter_kv_push import spawn_flush
        spawn_flush()
    except Exception:
        pass  # Preview generation must remain independent of publication.


def write_preview(now=None, *, data_root=None, log_root=None):
    now = now or datetime.now(SYD)
    root = Path(data_root) if data_root is not None else b.model_probability.default_root('au')
    day = now.astimezone(SYD).date().isoformat()
    prior = read_cache(root, day)
    if prior is None:
        import subprocess
        import sys
        try:
            status = json.loads((root / 'AU_Benter_Preview_Calibration_Status.json').read_text(encoding='utf-8'))
        except (OSError, ValueError, TypeError):
            status = {}
        failed = status.get('day') == day and status.get('status') == 'calibration_failed'
        payload = {'day': day, 'generated_at': now.isoformat(), 'label': '校準失敗' if failed else '校準準備中',
                   'status': 'calibration_failed' if failed else 'calibration_preparing', 'races': []}
        atomic_json(root / 'AU_Benter_Preview.json', payload)
        trigger_kv_flush()
        subprocess.Popen([sys.executable, __file__, '--cache-supervisor', str(root), day],
                         start_new_session=True, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return payload
    payload = build_preview(now, data_root=root, log_root=log_root, prior=prior)
    atomic_json(root / 'AU_Benter_Preview.json', payload)
    trigger_kv_flush()
    return payload


def throttled_worker(root=None, timeout=20, interval=120):
    """Cross-process throttle; one worker covers all meetings, including new ones."""
    import fcntl
    import subprocess
    import sys
    import time

    root = Path(root) if root is not None else b.model_probability.default_root('au')
    root.mkdir(parents=True, exist_ok=True)
    with (root / '.benter-preview.lock').open('a+') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 'busy'
        lock.seek(0)
        try:
            last = float(lock.read())
        except ValueError:
            last = 0
        now = time.time()
        if 0 <= now - last < interval:
            return 'throttled'
        lock.seek(0)
        lock.truncate()
        lock.write(str(now))
        lock.flush()
        try:
            subprocess.run([sys.executable, __file__, '--compute', str(root)], timeout=timeout, check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        except (subprocess.TimeoutExpired, subprocess.CalledProcessError, OSError) as exc:
            with (root / 'AU_Benter_Preview.warning.log').open('a', encoding='utf-8') as warnings:
                warnings.write(f'{datetime.now(SYD).isoformat()} Benter preview warning: {type(exc).__name__}: {exc}\n')
            return 'failed'
        return 'ok'


if __name__ == '__main__':
    import sys
    if sys.argv[1] == '--compute':
        write_preview(data_root=Path(sys.argv[2]))
    elif sys.argv[1] == '--build-cache':
        build_cache(Path(sys.argv[2]), sys.argv[3])
    elif sys.argv[1] == '--cache-supervisor':
        cache_supervisor(Path(sys.argv[2]), sys.argv[3])
    elif sys.argv[1] == '--worker':
        throttled_worker()
