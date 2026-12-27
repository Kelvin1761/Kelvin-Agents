import json
from pathlib import Path
import sys
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import nba_forward_tracker as tracker


def test_unregistered_evaluator_reports_ready_without_verdict(tmp_path):
    test = tracker.ForwardTest('v2', 'v2', 'EXP-test', 'unused', 'V2_600', '中期')
    script = SimpleNamespace(status=lambda *a: {'V2_600': {'ready': True, 'bets': 600}},
                             evaluate=lambda *a, **k: {'V2_600': {'test': 'V2_600', 'stop': True, 'n_bets': 600}})
    sent = []
    row = tracker.check(ledger=tmp_path, analysis=tmp_path, reports=tmp_path, tests=(test,),
                        loader=lambda _: script, notify=lambda *a: sent.append(a))['v2']
    assert 'error' not in row and '未登記' in str(row) and 'verdict' not in row
    assert sent and sent[0][0].endswith(':unverified') and '判決：' not in sent[0][1]


def test_ds_missing_family_does_not_skip_evaluator(tmp_path):
    test = next(t for t in tracker.FORWARD_TESTS if t.test == 'DS')
    path = tracker._frozen_file(test, tmp_path)
    path.write_text(json.dumps({'test': 'DS', 'n_bets': 150, 'days': 60, 'ci95': [-0.2, 0.1], 'verdict': 'holm_pending'}))
    calls = []
    script = SimpleNamespace(status=lambda *a: calls.append('status') or {'DS': {'ready': False}})
    tracker.check(ledger=tmp_path, analysis=tmp_path, reports=tmp_path, tests=(test,),
                  loader=lambda _: script, notify=lambda *a: None)
    assert calls


def test_segment_status_uses_current_model():
    module = tracker._load('docs/experiments/patches/nba_ms2_profit/evaluate.py')
    from nba_engine import model
    current = model.probability_model_id()
    result = module.segment_status([('old', [1])], lambda rows: {'ready': bool(rows), 'days': len(rows)}, {})
    assert result['probability_model_id'] == current and not result['ready']
    assert result['versions']['old']['ready']


def test_unregistered_missing_day_keeps_collecting(tmp_path, monkeypatch):
    test = tracker.ForwardTest('buffer', 'buffer', 'EXP-test', 'unused', 'V2_600', '')
    script = SimpleNamespace(status=lambda *a: {'V2_600': {'ready': False, 'bets': 5, 'blocked_day': '2000-01-01'}})
    rows = []
    board = SimpleNamespace(row=lambda *a, **k: {'key': a[0], **k}, publish=lambda domain, data, **k: rows.extend(data))
    monkeypatch.setattr(tracker, '_forward_board', lambda: board)
    tracker.check(ledger=tmp_path, analysis=tmp_path, reports=tmp_path, tests=(test,), loader=lambda _: script, notify=lambda *a: None)
    assert rows[0]['status'] == 'collecting' and '未登記規格' in rows[0]['note']


def test_ds_grouped_retry_preserves_frozen_and_reads_new_family(tmp_path, monkeypatch):
    test = next(t for t in tracker.FORWARD_TESTS if t.test == 'DS')
    path = tracker._frozen_file(test, tmp_path)
    path.write_text(json.dumps({'test': 'DS', 'n_bets': 150, 'days': 60, 'ci95': [-0.2, 0.1], 'verdict': 'holm_pending'}))
    fv, _ = tracker._fv()
    original = tracker._frozen_reading
    family = {'ready': False}
    def read(*args, **kwargs):
        if family['ready']:
            return fv.Reading(fv.VALID, {'test': 'DS', 'n_bets': 150, 'days': 60, 'ci95': [-0.2, 0.1], 'verdict': 'holm_pending', 'holm_p': 0.002})
        return original(*args, **kwargs)
    monkeypatch.setattr(tracker, '_frozen_reading', read)
    def run(fail):
        def load_ledger(*args):
            if fail:
                raise TimeoutError()
            return []
        def evaluate(*args, **kwargs):
            family['ready'] = True
            return {'DS': {}}
        mod = SimpleNamespace(_cache=lambda: {}, load_ledger=load_ledger, featured_records=lambda: [],
            build_rows=lambda *a: [], _sgm_days=lambda *a: [], status=lambda *a, **k: {'DS': {'ready': False}}, evaluate=evaluate)
        loader = lambda _: mod
        monkeypatch.setattr(tracker, '_load', loader)
        sent = []
        result = tracker.check(ledger=tmp_path, analysis=tmp_path, reports=tmp_path, tests=(test,), loader=loader, notify=lambda *a: sent.append(a))[test.key]
        return result, sent
    failed, _ = run(True)
    assert failed.get('bets') == 150 and failed.get('latest_error')
    recovered, sent = run(False)
    assert recovered.get('bets') == 150 and sent and sent[0][0].endswith(':holm')


def test_ds_pending_family_failure_visible_on_board_and_receipt(tmp_path, monkeypatch):
    test = next(t for t in tracker.FORWARD_TESTS if t.test == 'DS')
    tracker._frozen_file(test, tmp_path).write_text(json.dumps(
        {'test': 'DS', 'n_bets': 150, 'days': 60, 'ci95': [-0.2, 0.1], 'verdict': 'holm_pending'}))
    board = tracker._forward_board()
    rows = []
    monkeypatch.setattr(board, 'publish', lambda domain, data, **kwargs: rows.extend(data))
    monkeypatch.setattr(tracker, '_forward_board', lambda: board)
    for failure in ('讀帳', '寫入', '等待'):
        rows.clear()
        def load(*args):
            if failure == '讀帳':
                raise TimeoutError('讀帳失敗')
            return []
        def evaluate(*args, **kwargs):
            if failure == '寫入':
                raise OSError('寫入失敗')
            return {'DS': {}}
        module = SimpleNamespace(_cache=lambda: {}, load_ledger=load, featured_records=lambda: [],
            build_rows=lambda *a: [], _sgm_days=lambda *a: [],
            status=lambda *a, **k: {'DS': {'ready': False}}, evaluate=evaluate)
        loader = lambda _: module
        monkeypatch.setattr(tracker, '_load', loader)
        receipt = {}
        result = tracker.check(ledger=tmp_path, analysis=tmp_path, reports=tmp_path,
            tests=(test,), loader=loader, notify=lambda *a: None, receipt=receipt)[test.key]
        assert result['bets'] == 150 and 'Holm' in result['verdict']
        assert rows[0]['count'] == 150 and rows[0]['status'] == ('ready' if failure == '等待' else 'error')
        assert receipt['active_failed'] == (0 if failure == '等待' else 1)
        if failure != '等待':
            snapshot = {d: {'missing': True} for d in board.DOMAINS}
            snapshot['nba'] = {'missing': False, 'stale': False, 'age_hours': 0, 'tests': rows}
            assert any('DS' in line and '❌' in line for line in board.render(snapshot))
