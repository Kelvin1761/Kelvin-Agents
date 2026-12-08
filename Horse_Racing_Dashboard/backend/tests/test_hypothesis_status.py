import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / '.agents' / 'skills'))
from shared_wong_choi.hypothesis_status import experiment_index, hypothesis_status


def test_index_progress_and_gates(tmp_path):
    (tmp_path / 'INDEX.md').write_text('| [EXP-20260101-01](x) | date | AU | pace_quality | **REJECT**：原因 |\n', encoding='utf-8')
    exps = experiment_index(tmp_path)
    h = {'domain': 'au', 'cohort': ['tag:pace_quality'], 'state': 'watching',
         'progress': {'n': 10, 'need_n': 200, 'days': 2, 'need_days': 30}}
    result = hypothesis_status(h, exps)
    assert result['prior_experiments'] == [{'id': 'EXP-20260101-01', 'verdict': 'REJECT'}]
    assert result['progress']['n'] == 10 and result['next_gate'] == 'L3 夠數判'
    assert '等數據' in result['blocked_reason'] and 'REJECT' in result['blocked_reason'][1]
    assert hypothesis_status({**h, 'domain': 'nba'}, exps)['prior_experiments'] == []
    assert hypothesis_status({'state': 'supported'}, [])['next_gate'].startswith('L4')
    assert hypothesis_status({'state': 'supported', 'arm': 'x'}, [])['next_gate'] == 'forward 累積'
    assert hypothesis_status({'state': 'void', 'arm': 'x'}, [])['next_gate'] == '完'
    assert hypothesis_status({'state': 'watching'}, [])['progress'] is None
    assert hypothesis_status({'done_before': 'EXP-20260102-02'}, [])['prior_experiments'][0]['verdict'] == '索引未有判決'
