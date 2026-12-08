"""Power precheck adapter; callers must supply a dev-only baseline and effect.

The group gap is approximated by abs(effect_pp) / (1 - coverage),
assuming overall model calibration; it is not a measured group gap.
The pre-specified coverage < 0.5 restriction is narrower than the underlying
tool because the approximation distorts at high coverage.
"""
from __future__ import annotations

import importlib.util
import math
from pathlib import Path


def _runner(domain, base, gap_pp, coverage):
    path = Path(__file__).resolve().parents[1] / 'shared_racing' / 'scripts' / 'power_precheck.py'
    spec = importlib.util.spec_from_file_location('learning_power_precheck', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    args = (str(base), gap_pp / 100, coverage, 100, 50)
    return module.run_au(*args) if domain == 'au' else module.run_hkjc(*args, 'dev')


def power_check(proposal, *, base=None, runner=None):
    """Return a conservative status. Inject runner to test without replay."""
    domain = proposal.get('domain')
    if domain in ('nba', 'tennis'):
        return {'status': 'power_profile_missing'}
    if domain not in ('au', 'hkjc'):
        return {'status': 'power_error', 'error': 'unknown domain'}
    try:
        if not base:
            return {'status': 'power_profile_missing'}
        gap_pp, coverage = proposal['gap_pp'], proposal['coverage']
        if (type(gap_pp) not in (int, float) or not math.isfinite(gap_pp) or not 0 < gap_pp < 50
                or type(coverage) not in (int, float) or not math.isfinite(coverage) or not 0 < coverage < .5):
            return {'status': 'power_inputs_out_of_range'}
        report = (runner or _runner)(domain, base, gap_pp, coverage)
        rate = report.get('pass_rate')
        if rate is None:
            runs = report['runs']
            if len(runs) != 100 or any(r.get('verdict') not in ('PASS', 'REJECT') for r in runs):
                raise ValueError('incomplete or failed power runs')
            rate = sum(r['verdict'] == 'PASS' for r in runs) / len(runs)
        if type(rate) not in (int, float) or not math.isfinite(rate) or not 0 <= rate <= 1:
            raise ValueError('invalid pass rate')
        return {'status': 'rejected_power' if rate < .5 else 'queued_power' if rate < .8 else 'power_ok',
                'pass_rate': rate, 'gap_pp': gap_pp, 'coverage': coverage, 'seeds': 100, 'window': 'dev'}
    except Exception as exc:
        return {'status': 'power_error', 'error': f'{type(exc).__name__}: {exc}'}
