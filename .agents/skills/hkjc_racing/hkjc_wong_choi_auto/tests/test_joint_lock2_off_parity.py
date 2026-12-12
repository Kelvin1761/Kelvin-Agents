"""OFF output parity against the pre-lock2 orchestrator and stale-chip cleanup."""
import json
import subprocess
import types
from datetime import date, datetime
from unittest.mock import patch

from test_nonwriting_score_replay import fixture
from test_auto_outputs import auto_orchestrator as current
from hkjc_racing_engine import joint_lock2, live_priors, upcoming_entries


class FixedDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        value = cls(2026, 1, 1, 12, 0)
        return value.replace(tzinfo=tz) if tz else value


def old_orchestrator():
    source = subprocess.check_output([
        'git', 'show', 'HEAD:.agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts/hkjc_auto_orchestrator.py'
    ], text=True)
    module = types.ModuleType('pre_lock2_orchestrator')
    module.__file__ = current.__file__
    exec(compile(source, module.__file__, 'exec'), module.__dict__)
    return module


def test_off_artifacts_match_pre_change(tmp_path):
    old = old_orchestrator()
    outputs = []
    for module, name in ((old, 'before'), (current, 'off')):
        folder = tmp_path / name
        folder.mkdir()
        path, logic = fixture(folder)
        logic['race_analysis']['race_date'] = '2026-01-01'
        path.write_text(json.dumps(logic, ensure_ascii=False), encoding='utf-8')
        runner = module.HKJCAutoOrchestrator(path)
        with patch.object(joint_lock2, 'ENABLED', False), \
             patch.object(module, '_get_profile_scraper', return_value=None), \
             patch.object(live_priors, 'hk_today', return_value=date(2026, 1, 1)), \
             patch.object(upcoming_entries, 'datetime', FixedDateTime):
            result = runner.score_race(path)
        assert result is not None
        (folder / 'HKJC_Auto_Scoring.csv').write_text(module.render_meeting_csv([result]), encoding='utf-8')
        files = {p.name: p.read_bytes() for p in folder.iterdir()
                 if p.name != 'racing_run_log.jsonl'}
        assert set(files) == {'Race_1_Logic.json', 'Race_1_Auto_Analysis.md',
                              'Race_1_Auto_Scoring.csv', 'HKJC_Auto_Scoring.csv'}
        outputs.append(files)
    assert outputs[0].keys() == outputs[1].keys()
    for name in outputs[0]:
        assert outputs[0][name] == outputs[1][name], name


def test_off_clears_on_metadata(tmp_path):
    path, _ = fixture(tmp_path)
    runner = current.HKJCAutoOrchestrator(path)
    def mark(horses, j1_horses):
        horses['1']['python_auto']['joint_lock2'] = {
            'original_rank': 5, 'new_rank': 3, 'baseline_raw': 60,
            'j1_raw': 61, 'assigned_raw': 62,
        }
    with patch.object(current, '_get_profile_scraper', return_value=None), \
         patch.object(joint_lock2, 'ENABLED', True), \
         patch.object(joint_lock2, 'apply_lock2', side_effect=mark):
        on = runner.score_race(path)
    assert on is not None
    assert any('joint_lock2' in h['python_auto'] for h in on['horses'].values())
    with patch.object(current, '_get_profile_scraper', return_value=None), \
         patch.object(joint_lock2, 'ENABLED', False):
        off = runner.score_race(path)
    assert off is not None
    assert all('joint_lock2' not in h['python_auto'] for h in off['horses'].values())
    assert 'J1 試行' not in path.read_text(encoding='utf-8')
