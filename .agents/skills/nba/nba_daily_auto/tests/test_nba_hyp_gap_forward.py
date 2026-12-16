"""Forward cohort, cutoff, frozen verdict and tracker integration."""
import importlib.util
from pathlib import Path

REPO = Path(__file__).resolve().parents[5]
PATH = REPO / 'docs/experiments/patches/nba_hyp_gap_forward/evaluate.py'
spec = importlib.util.spec_from_file_location('nba_hyp_gap_forward_test', PATH)
F = importlib.util.module_from_spec(spec)
spec.loader.exec_module(F)


def test_cohort_uses_model_time_price_and_excludes_old_and_invalid(monkeypatch, tmp_path):
    def leg(day, p, price, y=1):
        return {'key': (day,), 'p_final': p, 'price_at_model': price, 'y': y}
    monkeypatch.setattr(F.ledger_api, 'evaluate', lambda **kw: {'legs': [
        leg('2026-12-08', .3, 2), leg('2026-12-09', .3, 2),
        leg('2026-12-09', .6, 2), leg('2026-12-09', .3, None),
        leg('2026-12-09', .3, 2, None)]})
    assert F.legs(tmp_path) == [{'d': '2026-12-09', 'p': .3, 'y': 1}, {'d': '2026-12-09', 'p': .3, 'y': None}]


def test_cut_and_frozen_result(tmp_path):
    from datetime import date, timedelta
    rows = [{'d': (date(2026, 12, 9) + timedelta(days=i)).isoformat(), 'p': .3, 'y': 1}
            for i in range(31) for _ in range(110)]
    assert not F.status(None, None, rows=rows[:3190])[F.TEST]['ready']
    r = F.evaluate(None, None, tmp_path, only=F.TEST, rows=rows)[F.TEST]
    assert r['n_legs'] == 3300 and r['days'] == 30 and r['verdict'] == 'supported'
    assert F.evaluate(None, None, tmp_path, only=F.TEST, rows=[])[F.TEST] == r
    assert F.evaluate(None, None, tmp_path, only='OTHER', rows=rows) == {}


def test_tracker_exposes_registered_arm():
    import nba_forward_tracker as tracker
    test = next(t for t in tracker.FORWARD_TESTS if t.test == F.TEST)
    assert test.cohort == ('gap:模型低過模型時隱含 ≥5pp',)
    assert tracker._verdict({'test': F.TEST, 'verdict': 'undecided'}) == 'UNDECIDED'
    board = tracker._board_row(tracker._forward_board(), test, {'days': 2, 'flagged_legs': 120, 'checkpoint': F.CHECKPOINT, 'ready': False})
    assert board['count'] == 2 and '120／3205' in board['note']


def test_scheduler_ledger_directory_and_threshold(tmp_path):
    day = '2026-12-09'
    base = {'target_date': day, 'game_tag': 'BOS-NYK', 'snapshot_id': 'snap',
            'snapshot_role': 'production', 'snapshot_created_at': '2026-12-09T10:00:00+00:00',
            'tip_off': '2026-12-09T12:00:00+00:00', 'tip_unknown': False,
            'post_tip': False, 'late_write': False, 'season_phase': 'REGULAR',
            'player': 'Player', 'market': 'pts', 'line': 20.5, 'side': 'over'}
    F.ledger_api.append_rows(tmp_path, day, [
        {**base, 'row_type': 'model_obs', 'p_final': .45, 'price_at_model': 2.0},
        {**base, 'row_type': 'settlement', 'outcome': 'hit', 'y': 1},
    ])
    assert F.legs(tmp_path / 'ledger') == [{'d': day, 'p': .45, 'y': 1}]
    assert F.at_least(.05 - 5e-10, .05)
    assert not F.at_least(.05 - 2e-9, .05)


def test_waits_for_unsettled_before_cutoff_not_after():
    from datetime import date, timedelta
    rows = [{'d': (date(2026, 12, 9) + timedelta(days=i)).isoformat(), 'p': .3, 'y': 1}
            for i in range(31) for _ in range(110)]
    rows[0]['y'] = None
    state = F.status(None, None, rows=rows)[F.TEST]
    assert not state['ready'] and state['days'] == 30 and state['unsettled'] == 1
    rows[0]['y'] = 1
    rows[-1]['y'] = None
    assert F.status(None, None, rows=rows)[F.TEST]['ready']


def test_decided_board_status():
    import nba_forward_tracker as tracker
    test = next(t for t in tracker.FORWARD_TESTS if t.test == F.TEST)
    board = tracker._board_row(tracker._forward_board(), test,
        {'days': 30, 'flagged_legs': 3300, 'checkpoint': F.CHECKPOINT,
         'ready': True, 'verdict': 'SUPPORTED'})
    assert board['status'] == 'decided'
    assert '紙上、未入分' in board['label']


def test_review_and_evaluator_share_five_pp_boundary():
    import sys
    sys.path.insert(0, str(REPO / '.agents/skills/shared_wong_choi'))
    import post_review_sports as review
    assert review._gap_band_open(-.05 + 5e-10) == '模型低過模型時隱含 ≥5pp'
    assert review._gap_band_open(-.05 + 2e-9) == '同模型時隱含 ±5pp'


def test_midband_supported_board_numbers_and_summary(monkeypatch):
    import nba_forward_tracker as tracker
    test = next(t for t in tracker.FORWARD_TESTS if t.test == 'H_MIDBAND')
    monkeypatch.setattr(tracker, 'FORWARD_TESTS', (test,))
    verdict = tracker._verdict({'test': test.test, 'verdict': 'supported'})
    assert verdict == 'SUPPORTED'
    item = {'days': 30, 'flagged_legs': 3300,
            'checkpoint': {'days': 30, 'flagged_legs': 3205},
            'ready': True, 'verdict': verdict}
    board = tracker._board_row(tracker._forward_board(), test, item)
    assert board['status'] == 'decided' and board['verdict'] == 'SUPPORTED'
    assert '3300/3205 腿' in tracker.summary_line({test.key: item})
    assert '殘差' in tracker._numbers(test, {'n_legs': 3300, 'days': 30,
                                             'primary_delta': .01, 'ci95': [.001, .02]})
