"""Power precheck adapter; callers must supply a dev-only baseline and effect.

The group gap is approximated by abs(effect_pp) / (1 - coverage),
assuming overall model calibration; it is not a measured group gap.
The pre-specified coverage < 0.5 restriction is narrower than the underlying
tool because the approximation distorts at high coverage.
"""
from __future__ import annotations

import importlib.util
import json
import math
from pathlib import Path


def _runner(domain, base, gap_pp, coverage):
    path = Path(__file__).resolve().parents[1] / 'shared_racing' / 'scripts' / 'power_precheck.py'
    spec = importlib.util.spec_from_file_location('learning_power_precheck', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    args = (str(base), gap_pp / 100, coverage, 100, 50)
    return module.run_au(*args) if domain == 'au' else module.run_hkjc(*args, 'dev')


def eligible_count(domain, raw):
    """Use the power ruler's own eligibility rules on the dev-only bytes."""
    import json
    import sys
    if domain == 'au':
        scripts = Path(__file__).resolve().parents[1] / 'au_racing' / 'au_wong_choi_auto' / 'scripts'
        if str(scripts) not in sys.path:
            sys.path.insert(0, str(scripts))
        import au_logloss_ruler
        races = au_logloss_ruler.eligible(json.loads(raw)['races'])
        days = au_logloss_ruler.scored_days(races)
        return sum(r['date'] in days for r in races)
    path = Path(__file__).resolve().parents[1] / 'shared_racing' / 'scripts' / 'power_precheck.py'
    spec = importlib.util.spec_from_file_location('learning_power_precheck', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    lines = [json.loads(line) for line in raw.decode().splitlines() if line.strip()]
    if not module.hkjc_slope_races(lines):
        return 0
    spec = importlib.util.spec_from_file_location('learning_hkjc_ruler', module.HKJC_V5)
    ruler = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ruler)
    races = {(x['meeting'], x['race']): x for x in lines if 'horses' in x}
    return len(ruler.dev_scored_keys(races, sorted(races)))


def validate_calibration(domain, raw):
    """Run the baseline calibrations used by the power runner and its ruler."""
    import json
    import sys
    import numpy as np
    path = Path(__file__).resolve().parents[1] / 'shared_racing' / 'scripts' / 'power_precheck.py'
    spec = importlib.util.spec_from_file_location('learning_power_precheck', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    try:
        if domain == 'au':
            if str(module.AU_SCRIPTS) not in sys.path:
                sys.path.insert(0, str(module.AU_SCRIPTS))
            import au_logloss_ruler as ruler
            races = ruler.eligible(json.loads(raw)['races'])
            xy = [ruler._xy(r, version='v2') for r in races]
            alpha = ruler._fit(np.concatenate([x for x, _ in xy]),
                               np.concatenate([y for _, y in xy]))[1]
            params = ruler.calibrations(races, version='v2')
            values = [alpha, *(v for fit in params.values() for v in fit)]
        elif domain == 'hkjc':
            lines = [json.loads(line) for line in raw.decode().splitlines() if line.strip()]
            X, Y = [], []
            for race in module.hkjc_slope_races(lines):
                horses = [h for h in race['horses'] if h.get('pos')]
                scores = np.array([h['raw'] for h in horses])
                X.extend(scores - scores.mean())
                Y.extend(h['pos'] <= 3 for h in horses)
            alpha = module._slope(np.array(X), np.array(Y, float))
            spec = importlib.util.spec_from_file_location('learning_hkjc_ruler', module.HKJC_V5)
            ruler = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(ruler)
            races = {(x['meeting'], x['race']): x for x in lines if 'horses' in x}
            lo, hi = ruler.WIN['dev']
            dev = [races[k] for k in sorted(races) if lo <= races[k]['date'] <= hi]
            fits = [ruler.fit([r for r in dev if ruler.season(r['date']) < ts])
                    for ts in (2021, 2022, 2023)]
            values = [alpha, *(v for fit in fits for v in fit)]
        else:
            raise ValueError('unsupported calibration domain')
        if not all(math.isfinite(v) for v in values) or alpha == 0:
            raise ValueError('nonfinite or zero calibration')
    except Exception as exc:
        raise ValueError(f'power calibration failed: {type(exc).__name__}: {exc}') from exc


def summarize_runs(report):
    runs = report['runs']
    if not isinstance(runs, list) or len(runs) < 100:
        raise ValueError('incomplete power runs')
    seeds = [r.get('seed') for r in runs if isinstance(r, dict)]
    if (len(seeds) != len(runs) or any(type(seed) is not int or seed < 0 for seed in seeds)
            or len(set(seeds)) != len(seeds)
            or any(r.get('verdict') not in ('PASS', 'REJECT') for r in runs)):
        raise ValueError('invalid power runs')
    return len(runs), sum(r['verdict'] == 'PASS' for r in runs) / len(runs)


def power_check(proposal, *, base=None, runner=None, capture=None):
    """Return a conservative status. Inject runner to test without replay."""
    domain = proposal.get('domain')
    if domain in ('nba', 'tennis'):
        return {'status': 'power_profile_missing'}
    if domain not in ('au', 'hkjc'):
        return {'status': 'power_error', 'error': 'unknown domain'}
    if domain == 'hkjc' and proposal.get('version') == 2:
        return {'status': 'power_profile_missing', 'error': 'HKJC v2 offset power runner unavailable'}
    try:
        if not base:
            return {'status': 'power_profile_missing'}
        gap_pp, coverage = proposal['gap_pp'], proposal['coverage']
        if (type(gap_pp) not in (int, float) or not math.isfinite(gap_pp) or not 0 < gap_pp < 50
                or type(coverage) not in (int, float) or not math.isfinite(coverage) or not 0 < coverage < .5):
            return {'status': 'power_inputs_out_of_range'}
        report = (runner or _runner)(domain, base, gap_pp, coverage)
        count, rate = summarize_runs(report)
        # Match result persistence before the caller reserves its dev snapshot.
        json.dumps(report, ensure_ascii=False, sort_keys=True, allow_nan=False).encode('utf-8')
        if capture is not None: capture.append(report)
        return {'status': 'rejected_power' if rate < .5 else 'queued_power' if rate < .8 else 'power_ok',
                'pass_rate': rate, 'gap_pp': gap_pp, 'coverage': coverage, 'seeds': count, 'window': 'dev'}
    except Exception as exc:
        return {'status': 'power_error', 'error': f'{type(exc).__name__}: {exc}'}
