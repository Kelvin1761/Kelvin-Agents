from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from learning_power import power_check


@pytest.mark.parametrize(('rate', 'status'), [(.499, 'rejected_power'), (.5, 'queued_power'),
                                               (.799, 'queued_power'), (.8, 'power_ok')])
def test_boundaries(rate, status):
    seen = []
    def runner(*args):
        seen.append(args)
        return {'runs': [{'seed': i, 'verdict': 'PASS' if i < round(rate * 1000) else 'REJECT'} for i in range(1000)]}
    result = power_check({'domain': 'au', 'gap_pp': 4, 'coverage': .2}, base='dev.json', runner=runner)
    assert result['status'] == status
    assert seen == [('au', 'dev.json', 4, .2)]


def test_missing_profile_and_runner_error():
    assert power_check({'domain': 'nba'})['status'] == 'power_profile_missing'
    def fail(*args):
        raise OSError('failed')
    assert power_check({'domain': 'hkjc', 'gap_pp': 4, 'coverage': .2}, base='dev', runner=fail)['status'] == 'power_error'
    assert power_check({'domain': 'au', 'gap_pp': 4, 'coverage': .2})['status'] == 'power_profile_missing'


def test_failed_run_is_not_a_rejection():
    runner = lambda *args: {'runs': [{'verdict': 'ERROR'}] * 100}
    assert power_check({'domain': 'au', 'gap_pp': 4, 'coverage': .2}, base='dev', runner=runner)['status'] == 'power_error'
