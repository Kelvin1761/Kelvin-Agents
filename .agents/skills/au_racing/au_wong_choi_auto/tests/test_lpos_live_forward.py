import json
import sys
from datetime import date
from pathlib import Path

import pytest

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
    assert calls == ['results'] and a['coverage']['lpos_share'] == .5 and a['coverage']['races_order_changed'] == 1
    data.append(race())
    b = live.run(tmp_path, out, today=date(2026, 12, 16), verdict_file=verdict)
    assert b['evaluation']['verdict'] == 'PRIMARY_WIN' and calls == ['results', 'results', 'evaluate']
    live.run(tmp_path, tmp_path / 'other', today=date(2026, 12, 16), verdict_file=verdict)
    assert calls == ['results', 'results', 'evaluate']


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
        def publish(*args, **_kw): calls.append(args)
    monkeypatch.setattr(tracker, '_forward_board', lambda: Board)
    messages = []
    report = tracker.check(work_dir=tmp_path, push=lambda s: messages.append(s) or True, run=run, tests=(test,))
    assert report[test.key]['done'] and len(messages) == 1
    assert 'au_lpos_live_forward.py' in calls[0][1] and calls[1][0] == 'au'



def test_results_exclude_incomplete_cancelled_and_wrong_name(tmp_path, monkeypatch):
    import unified_reflector_core as core
    meeting = tmp_path / 'meeting'
    meeting.mkdir()
    (meeting / 'Race_Start_Times.json').write_text(json.dumps({'abandoned': [2]}))
    rows = [{'n': i, 'name': name, 'base': i, 'cand': i, 'status': 'ok'}
            for i, name in enumerate(('Alpha', 'Beta', 'Gamma', 'Delta'), 1)]
    entries = [{'horse_no': r['n'], 'horse_name': r['name'], 'placing': r['n']} for r in rows]
    results = {1: {'results': entries}, 2: {'results': entries},
               3: {'results': entries[:3]},
               4: {'results': [dict(e, horse_name='Wrong') if e['horse_no'] == 4 else e for e in entries]}}
    monkeypatch.setattr(core, 'find_existing_results_file', lambda *args: tmp_path / 'results.json')
    monkeypatch.setattr(core, 'load_structured_results', lambda *args: results)
    races = [{'meeting_path': meeting, 'race': n, 'rows': rows} for n in range(1, 5)]
    joined = live.join_results(races)
    assert [r.get('excluded_reason') for r in joined] == [None, 'cancelled',
            'incomplete_results', 'identity_mismatch']
    assert [r['pos'] for r in joined[0]['rows']] == [1, 2, 3, 4]


def test_gapped_results_are_excluded(tmp_path, monkeypatch):
    import unified_reflector_core as core
    entries = [{'horse_no': n, 'horse_name': str(n), 'placing': pos} for n, pos in enumerate((1, 2, 3, 8), 1)]
    monkeypatch.setattr(core, 'find_existing_results_file', lambda *a: tmp_path / 'results.json')
    monkeypatch.setattr(core, 'load_structured_results', lambda *a: {1: {'results': entries}})
    rows = [{'n': n, 'name': str(n)} for n in range(1, 5)]
    assert live.join_results([{'meeting_path': tmp_path, 'race': 1, 'rows': rows}])[0]['excluded_reason'] == 'incomplete_results'


def test_only_included_count_and_frozen_retry(tmp_path, monkeypatch):
    monkeypatch.setattr(live, 'TARGET_RACES', 2)
    data = [race(), race(), race()]
    monkeypatch.setattr(live, 'collect', lambda root: data)
    monkeypatch.setattr(live, 'join_results', lambda rows: [rows[0], dict(rows[1], excluded_reason='cancelled'), dict(rows[2], excluded_reason='incomplete_results')])
    monkeypatch.setattr(live, 'evaluate', lambda rows: {'verdict': 'PASS'})
    output, verdict = tmp_path / 'status', tmp_path / 'verdict'
    status = live.run(tmp_path, output, verdict_file=verdict)
    assert status['races_collected'] == 1 and not verdict.exists()
    monkeypatch.setattr(live, 'join_results', lambda rows: [rows[0], rows[1], dict(rows[2], excluded_reason='cancelled')])
    status = live.run(tmp_path, output, verdict_file=verdict)
    assert status['races_collected'] == 2 and verdict.exists()
    frozen = json.loads(verdict.read_text())
    assert len(frozen['included']) == 2 and len(frozen['cohort_sha256']) == 64
    monkeypatch.setattr(live, 'collect', lambda root: (_ for _ in ()).throw(AssertionError('recomputed')))
    assert live.run(tmp_path, output, verdict_file=verdict)['evaluation']['verdict'] == 'PASS'


def test_cohort_retry_after_evaluation_error_uses_frozen_rows(tmp_path, monkeypatch):
    monkeypatch.setattr(live, 'TARGET_RACES', 1)
    monkeypatch.setattr(live, 'collect', lambda root: [race()])
    monkeypatch.setattr(live, 'join_results', lambda rows: rows)
    monkeypatch.setattr(live, 'evaluate', lambda rows: (_ for _ in ()).throw(RuntimeError('retry')))
    verdict = tmp_path / 'verdict'
    with pytest.raises(RuntimeError):
        live.run(tmp_path, tmp_path / 'status', verdict_file=verdict)
    monkeypatch.setattr(live, 'collect', lambda root: (_ for _ in ()).throw(AssertionError('recomputed')))
    monkeypatch.setattr(live, 'join_results', lambda rows: (_ for _ in ()).throw(AssertionError('rejoined')))
    monkeypatch.setattr(live, 'evaluate', lambda rows: {'verdict': 'PASS'})
    assert live.run(tmp_path, tmp_path / 'status', verdict_file=verdict)['evaluation']['verdict'] == 'PASS'


def test_explicit_dnf_and_dead_heat_are_included(tmp_path, monkeypatch):
    import unified_reflector_core as core
    entries = [{'horse_no': n, 'horse_name': str(n), 'placing': pos,
                'finish_marker': 'DNF' if pos == 99 else ''}
               for n, pos in enumerate((1, 1, 2, 3, 99), 1)]
    monkeypatch.setattr(core, 'find_existing_results_file', lambda *a: tmp_path / 'results.json')
    monkeypatch.setattr(core, 'load_structured_results', lambda *a: {1: {'results': entries}})
    rows = [{'n': n, 'name': str(n)} for n in range(1, 6)]
    result = live.join_results([{'meeting_path': tmp_path, 'race': 1, 'rows': rows}])[0]
    assert 'excluded_reason' not in result and result['rows'][-1]['pos'] == 99


@pytest.mark.parametrize("status,baseline", [("ok", 70), ("input_error", 80)])
def test_collect_rejects_tampered_snapshot(tmp_path, monkeypatch, status, baseline):
    import hashlib
    from datetime import datetime, timezone, timedelta
    import corpus_paths
    import unified_reflector_core as core
    from sealed_snapshot import SnapshotCorrupt
    meeting = tmp_path / '2026-12-16 Track'
    snapshot = meeting / 'snapshot'
    snapshot.mkdir(parents=True)
    logic = snapshot / 'Race_1_Logic.json'
    doc = {'horses': {'1': {'horse_number': 1, 'python_auto': {'ability_score': 80, 'score_pre_lpos': baseline, 'lpos_status': status}}}}
    logic.write_text(json.dumps(doc))
    raw = logic.read_bytes()
    (snapshot / 'manifest.json').write_text(json.dumps({'files': [{'name': logic.name, 'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()}]}))
    now = datetime(2026, 12, 16, tzinfo=timezone.utc)
    monkeypatch.setattr(corpus_paths, 'meeting_dirs', lambda root: [meeting])
    monkeypatch.setattr(core, 'select_prerace_snapshot', lambda *args, **kwargs: (snapshot, now, now + timedelta(hours=1)))
    assert live.collect(tmp_path)[0]['rows'][0]['cand'] == 80
    doc['horses']['1']['python_auto']['ability_score'] = 30
    logic.write_text(json.dumps(doc))
    with pytest.raises(SnapshotCorrupt):
        live.collect(tmp_path)
