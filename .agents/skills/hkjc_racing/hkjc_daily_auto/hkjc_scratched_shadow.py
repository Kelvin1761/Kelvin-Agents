"""Re-score a temporary meeting copy with legacy start counts, for observation only."""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
ORCHESTRATOR = ROOT / '.agents/skills/hkjc_racing/hkjc_wong_choi/scripts/hkjc_orchestrator.py'
SHARED = ROOT / '.agents/skills/shared_racing/scripts'
sys.path.insert(0, str(SHARED))
import model_probability as probability  # noqa: E402
import hkjc_shadow_timing as shadow_timer  # noqa: E402

OUTPUT = 'HKJC_Scratched_Starts_Shadow.json'


def _read_races(folder):
    races = {}
    for path in folder.glob('Race_*_Logic.json'):
        match = re.fullmatch(r'Race_(\d+)_Logic.json', path.name)
        if not match:
            continue
        logic = json.loads(path.read_text(encoding='utf-8'))
        horses, model_id = logic['horses'], probability.effective_model_id(logic)
        rows = {}
        for no, horse in horses.items():
            data, auto = horse.get('_data') or {}, horse.get('python_auto') or {}
            count = data.get('hk_starts')
            raw = auto.get('ability_score_raw')
            if count is None or raw is None or not horse.get('horse_name'):
                raise ValueError(f'{path.name} horse {no}: missing count, score or name')
            raw = float(raw)
            if not math.isfinite(raw):
                raise ValueError(f'{path.name} horse {no}: invalid score')
            rows[str(no)] = {'name': horse['horse_name'], 'count': int(count), 'raw': raw,
                             'model_id': model_id}
        if not rows:
            raise ValueError(f'{path.name}: empty field')
        races[match.group(1)] = rows
    if not races:
        raise ValueError('no scored races')
    return races


def _require_quiet_group():
    """Never consume an arm while a child can still be writing this copy.

    The caller owns an isolated session. The outer scheduler always cleans
    up that group on exit. We only inspect membership, never signal PIDs.
    """
    owner = os.getpid()
    if owner != os.getpgrp() or owner != os.getsid(0):
        raise RuntimeError('shadow session ownership not established')
    try:
        # A separate session keeps this short-lived observer out of our group.
        result = subprocess.run(['/bin/ps', '-A', '-o', 'pid=,pgid='],
                                capture_output=True, text=True, check=True,
                                start_new_session=True, timeout=2)
        members = []
        for line in result.stdout.splitlines():
            pid, pgid = line.split()
            if not (pid.isdecimal() and pgid.isdecimal()):
                raise ValueError('invalid process listing')
            if int(pgid) == owner:
                members.append(int(pid))
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise RuntimeError('shadow process group not verified') from exc
    if members != [owner]:
        raise RuntimeError('shadow process group is not idle')


def _run_copy(copy_dir, timeout, legacy):
    env = os.environ.copy()
    env.pop('WC_HKJC_FREEZE_STATS_TO', None)
    env.update(WC_HKJC_LEGACY_SCRATCH_COUNT=str(int(legacy)), WC_HKJC_LIVE_CARD='1',
               WC_DISABLE_POST_SUCCESS_DEPLOY='1', WC_HKJC_SHADOW='1')
    env['WC_HKJC_PROFILE_CACHE_DIR'] = str(copy_dir / '.hkjc_cache')
    cmd = [sys.executable, str(ORCHESTRATOR), str(copy_dir), '--auto',
           '--validate-engine', '--skip-cloudflare-deploy']
    # Keep both subprocesses in the scheduler's process group so its race-day
    # cutoff can always stop the complete tree. Standalone runs own a group.
    standalone = not (env.get('WC_HKJC_OUTER_SHADOW') == '1' and os.getpid() == os.getpgrp())
    process = subprocess.Popen(cmd, env=env, cwd=ROOT, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, pass_fds=shadow_timer.pass_fds(),
                               start_new_session=standalone)
    try:
        try:
            code = process.wait(timeout=timeout)
        finally:
            if standalone:
                shadow_timer.stop_owned_group(process)
    except subprocess.TimeoutExpired:
        if not standalone:
            # The outer scheduler owns this process group and clears all survivors
            # when the comparison worker exits, even after a nested timeout.
            try:
                process.kill()
            except ProcessLookupError:
                pass
        process.wait(timeout=5)
        raise TimeoutError('shadow scoring timed out')
    if code:
        raise RuntimeError(f'shadow scoring exited {code}')
    if not standalone:
        _require_quiet_group()


def run(meeting_dir, calibration_path, timeout=900):
    meeting_dir = Path(meeting_dir)
    date = meeting_dir.name[:10]
    calibration = json.loads(Path(calibration_path).read_text(encoding='utf-8'))
    if (calibration.get('status') != 'ok' or not calibration.get('fit_until')
            or calibration['fit_until'] >= date):
        raise ValueError('calibration unavailable or not fitted before meeting')
    if not probability.is_split_calibration(calibration):
        raise ValueError('calibration predates the engine/blend split; refit first')
    beta = float(calibration['beta_win'])
    if not math.isfinite(beta):
        raise ValueError('invalid calibration beta')
    production = _read_races(meeting_dir)
    deadline = time.monotonic() + min(timeout, 1200)
    # A copied symlink could redirect a child process into production.
    size = 0
    if meeting_dir.is_symlink():
        raise ValueError('cannot copy symlinked meeting')
    for path in meeting_dir.rglob('*'):
        if path.is_symlink():
            raise ValueError('meeting contains symlinks; cannot safely copy')
        if path.is_file():
            size += path.stat().st_size
    if size > 1_000_000_000:
        tmp = Path(tempfile.gettempdir()).resolve()
        external = Path('/Volumes/Kelvin Hardisk 1')
        if not os.path.ismount(external) or not tmp.is_relative_to(external):
            raise ValueError('large meeting requires TMPDIR on mounted external disk')
        if shutil.disk_usage('/System/Volumes/Data').free < 10 * 1024**3:
            raise ValueError('internal disk below 10 GiB')
    with tempfile.TemporaryDirectory(prefix='hkjc-scratched-shadow-') as temp:
        outputs = []
        for label, legacy_mode in (('new', False), ('legacy', True)):
            copy_dir = Path(temp) / label / meeting_dir.name
            shadow_timer.begin(label, 'copy')
            copied = False
            try:
                shutil.copytree(meeting_dir, copy_dir, symlinks=True)
                if any(p.is_symlink() for p in copy_dir.rglob('*')):
                    raise ValueError('copy contains symlink')
                # Force both copies to rebuild from identical initial inputs.
                for path in copy_dir.glob('Race_*_Logic.json'):
                    path.unlink()
                copied = True
            finally:
                shadow_timer.end(label, 'copy', ok=copied)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('shadow scoring timed out')
            _run_copy(copy_dir, remaining, legacy_mode)
            outputs.append(_read_races(copy_dir))
            # Never keep two complete sets of temporary inputs on disk.
            shutil.rmtree(copy_dir)
        new, legacy = outputs
        if new.keys() != legacy.keys() or new.keys() != production.keys():
            raise ValueError('race fields differ')
        mismatches = []
        result = {}
        for race, horses in new.items():
            old = legacy[race]
            prod = production[race]
            if horses.keys() != old.keys() or horses.keys() != prod.keys():
                raise ValueError(f'race {race}: horse fields differ')
            nums = sorted(horses, key=int)
            if any(horses[n]['name'] != old[n]['name'] or horses[n]['name'] != prod[n]['name'] for n in nums):
                raise ValueError(f'race {race}: horse identities differ')
            if any(horses[n]['model_id'] != calibration.get('model_id') or
                   old[n]['model_id'] != calibration.get('model_id') or
                   prod[n]['model_id'] != calibration.get('model_id') for n in nums):
                raise ValueError(f'race {race}: scoring contract differs from calibration')
            new_p = probability.win_probs([horses[n]['raw'] for n in nums], beta)
            old_p = probability.win_probs([old[n]['raw'] for n in nums], beta)
            prod_p = probability.win_probs([prod[n]['raw'] for n in nums], beta)
            for n, a, c in zip(nums, new_p, prod_p):
                if (horses[n]['count'] != prod[n]['count'] or
                        not math.isclose(horses[n]['raw'], prod[n]['raw'], rel_tol=0, abs_tol=1e-12) or
                        not math.isclose(float(a), float(c), rel_tol=0, abs_tol=1e-12)):
                    mismatches.append({'race': race, 'horse_no': int(n),
                                       'new_starts': horses[n]['count'], 'production_starts': prod[n]['count'],
                                       'new_raw_score': horses[n]['raw'], 'production_raw_score': prod[n]['raw'],
                                       'new_win_probability': float(a), 'production_win_probability': float(c)})
            if not any(horses[n]['count'] != old[n]['count'] for n in nums):
                continue
            result[race] = [{'horse_no': int(n), 'horse_name': horses[n]['name'],
                             'new_win_probability': float(a), 'legacy_win_probability': float(b),
                             'win_probability_difference': float(a - b), 'production_win_probability': float(c),
                             'new_starts': horses[n]['count'], 'legacy_starts': old[n]['count']}
                            for n, a, b, c in zip(nums, new_p, old_p, prod_p)]
        payload = {'meeting': meeting_dir.name, 'captured_at': datetime.now(timezone.utc).isoformat(),
                   'calibration_fit_until': calibration['fit_until'],
                   'calibration_model_id': calibration['model_id'], 'beta_win': beta, 'races': result,
                   'control_mismatch': mismatches}
        if mismatches:
            print(f'⚠️ scratched starts shadow control_mismatch: {len(mismatches)} horse(s)', flush=True)
        output = meeting_dir / OUTPUT
        # Atomic replace prevents a failed run from leaving partial JSON.
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=meeting_dir,
                                         prefix='.scratched-shadow-', delete=False) as f:
            temp_output = Path(f.name)
            try:
                json.dump(payload, f, ensure_ascii=False, indent=2)
                f.write('\n')
            except BaseException:
                temp_output.unlink(missing_ok=True)
                raise
        try:
            temp_output.replace(output)
        finally:
            temp_output.unlink(missing_ok=True)
    return payload


if __name__ == '__main__':
    run(Path(sys.argv[1]), Path(sys.argv[2]))
