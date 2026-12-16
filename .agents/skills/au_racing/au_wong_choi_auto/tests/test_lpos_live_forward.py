import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / 'scripts'))
sys.path.insert(0, str(Path(__file__).parents[2] / 'au_daily_auto'))
import au_lpos_live_forward as live
import au_forward_tracker as tracker
import au_healthcheck as health


def race(day='2026-12-16'):
    return {'date': day, 'meeting': 'test', 'meeting_path': Path('/test'), 'race': 1, 'rows': [
        {'n': 1, 'base': 10, 'cand': 11, 'status': 'ok'},
        {'n': 2, 'base': 11, 'cand': 10, 'status': 'no_prerace_page'}]}


def test_blind_until_target_and_single_frozen_verdict(tmp_path, monkeypatch):
    monkeypatch.setattr(live, 'TARGET_RACES', 2)
    data = [race()]
    monkeypatch.setattr(live, 'collect', lambda root: data)
    calls = []
    monkeypatch.setattr(live, 'join_results', lambda rows: calls.append('results') or rows)
    monkeypatch.setattr(live, 'evaluate', lambda rows: calls.append('evaluate') or {'verdict': 'PRIMARY_WIN'})
    out, verdict = tmp_path / 'status', tmp_path / 'verdict'
    a = live.run(tmp_path, out, today=date(2026, 12, 16), verdict_file=verdict)
    assert not calls and a['coverage']['lpos_share'] == .5 and a['coverage']['races_order_changed'] == 1
    data.append(race())
    b = live.run(tmp_path, out, today=date(2026, 12, 16), verdict_file=verdict)
    assert b['evaluation']['verdict'] == 'PRIMARY_WIN' and calls == ['results', 'evaluate']
    live.run(tmp_path, tmp_path / 'other', today=date(2026, 12, 16), verdict_file=verdict)
    assert calls == ['results', 'evaluate']


def test_tracker_executes_and_publishes_registration(tmp_path, monkeypatch):
    test = next(t for t in tracker.FORWARD_TESTS if t.experiment == live.EXPERIMENT_ID)
    calls = []
    def run(cmd):
        calls.append(cmd)
        (tmp_path / test.status_file).write_text(json.dumps({'races_collected': 2500, 'evaluation': {'verdict': 'PRIMARY_WIN'}}))
        return 0, ''
    class Board:
        @staticmethod
        def row(*args, **kwargs): return args, kwargs
        @staticmethod
        def publish(*args): calls.append(args)
    monkeypatch.setattr(tracker, '_forward_board', lambda: Board)
    messages = []
    report = tracker.check(work_dir=tmp_path, push=lambda s: messages.append(s) or True, run=run, tests=(test,))
    assert report[test.key]['done'] and len(messages) == 1
    assert 'au_lpos_live_forward.py' in calls[0][1] and calls[1][0] == 'au'


def test_health_coverage_threshold_and_no_data(monkeypatch, tmp_path):
    monkeypatch.setattr(live, 'collect', lambda root, **kw: [race()])
    assert health.lpos_coverage_advisories('2026-12-16', root=tmp_path) == []
    r = race()
    r['rows'][0]['status'] = 'no_history'
    monkeypatch.setattr(live, 'collect', lambda root, **kw: [r])
    assert '⚠️' in health.lpos_coverage_advisories('2026-12-16', root=tmp_path)[0]
    monkeypatch.setattr(live, 'collect', lambda root, **kw: [])
    assert '不足' in health.lpos_coverage_advisories('2026-12-16', root=tmp_path)[0]
