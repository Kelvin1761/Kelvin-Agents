from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from learning_power import power_check


def test_hkjc_v2_cannot_use_legacy_synthetic_runner():
    def runner(*args):
        pytest.fail('legacy runner must not execute')
    result = power_check({'domain': 'hkjc', 'version': 2, 'gap_pp': 4, 'coverage': .2}, base='dev', runner=runner)
    assert result['status'] == 'power_profile_missing'


@pytest.mark.parametrize(('rate', 'status'), [(.499, 'rejected_power'), (.5, 'queued_power'),
                                               (.799, 'queued_power'), (.8, 'power_ok')])
@pytest.mark.parametrize('domain', ['au', 'hkjc'])
def test_boundaries(rate, status, domain):
    seen = []
    def runner(*args):
        seen.append(args)
        return {'runs': [{'seed': i, 'verdict': 'PASS' if i < round(rate * 1000) else 'REJECT'} for i in range(1000)]}
    result = power_check({'domain': domain, 'gap_pp': 4, 'coverage': .2}, base='dev.json', runner=runner)
    assert result['status'] == status
    assert seen == [(domain, 'dev.json', 4, .2)]


def test_missing_profile_and_runner_error():
    assert power_check({'domain': 'nba'})['status'] == 'power_profile_missing'
    def fail(*args):
        raise OSError('failed')
    assert power_check({'domain': 'hkjc', 'gap_pp': 4, 'coverage': .2}, base='dev', runner=fail)['status'] == 'power_error'
    assert power_check({'domain': 'au', 'gap_pp': 4, 'coverage': .2})['status'] == 'power_profile_missing'


def test_failed_run_is_not_a_rejection():
    runner = lambda *args: {'runs': [{'verdict': 'ERROR'}] * 100}
    assert power_check({'domain': 'au', 'gap_pp': 4, 'coverage': .2}, base='dev', runner=runner)['status'] == 'power_error'


def test_au_singular_warmup_rejected():
    import json
    from datetime import date, timedelta
    from learning_power import eligible_count, validate_calibration
    races = [{'date': (date(2026, 8, 5) + timedelta(days=i)).isoformat(),
              'meeting': 'm', 'race': i,
              'rows': [{'pos': p, 'ability': 1} for p in (1, 2, 3, 4)]}
             for i in range(21)]
    raw = json.dumps({'races': races}).encode()
    assert eligible_count('au', raw) == 1
    with pytest.raises(ValueError, match='calibration failed'):
        validate_calibration('au', raw)


def test_hkjc_missing_first_training_season_rejected():
    import json
    from learning_power import eligible_count, validate_calibration
    races = [{'date': '2021-09-01', 'meeting': 'm', 'race': 1,
              'horses': [{'n': p, 'pos': p, 'raw': p} for p in range(1, 6)]}]
    raw = ''.join(json.dumps(r) + '\n' for r in races).encode()
    assert eligible_count('hkjc', raw) == 1
    with pytest.raises(ValueError, match='calibration failed'):
        validate_calibration('hkjc', raw)


@pytest.mark.parametrize('domain', ['au', 'hkjc'])
def test_calibration_accepts_synthetic_viable_corpus(domain):
    import json
    from datetime import date, timedelta
    import numpy as np
    from learning_power import eligible_count, validate_calibration
    rng = np.random.default_rng(819)
    races = []
    for i in range(30):
        n = 5 + i % 4
        scores = rng.normal(size=n)
        positions = rng.permutation(np.arange(1, n + 1))
        if domain == 'au':
            day = (date(2026, 8, 5) + timedelta(days=i)).isoformat()
            races.append({'date': day, 'meeting': day + '_test', 'race': i,
                          'rows': [{'pos': int(p), 'ability': float(x)} for p, x in zip(positions, scores)]})
        else:
            day = '2020-09-01' if i < 20 else '2021-09-01'
            races.append({'date': day, 'meeting': day, 'race': i,
                          'horses': [{'n': j, 'pos': int(p), 'raw': float(x)}
                                     for j, (p, x) in enumerate(zip(positions, scores))]})
    raw = (json.dumps({'races': races}) if domain == 'au' else
           ''.join(json.dumps(r) + '\n' for r in races)).encode()
    assert eligible_count(domain, raw) > 0
    validate_calibration(domain, raw)
