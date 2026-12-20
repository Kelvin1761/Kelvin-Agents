import json
import pytest
from tracking_profile import run


def test_synthetic_profiler_isolated_cold_and_warm():
    result = run(days=6, ledger_rows_per_day=20)
    assert result['synthetic_only'] and result['cold_warm_equal_excluding_timestamp']
    cold, warm = result['runs']['cold'], result['runs']['warm']
    for run_result in (cold, warm):
        assert run_result['covered_days'] == 6 and run_result['result_status'] == 'valid'
        assert run_result['v2_status'] == 'valid' and run_result['recal_status'] == 'valid'
        assert run_result['counters']['ledger_open'] >= 6
    assert cold['counters']['ledger_open'] > warm['counters']['ledger_open']
    # Six synthetic reports trigger the same sidecar and odds more than once.
    assert warm['counters']['sidecar_read'] > 6
    assert warm['counters']['odds_read'] == 12
    assert '/Users/' not in json.dumps(result) and 'SYN_FAKE' not in json.dumps(result)


@pytest.mark.parametrize('days, rows', [(0, 1), (91, 1), (1, -1), (1, 501), (True, 2)])
def test_unbounded_fixture_rejected(days, rows):
    with pytest.raises(ValueError):
        run(days, rows)
