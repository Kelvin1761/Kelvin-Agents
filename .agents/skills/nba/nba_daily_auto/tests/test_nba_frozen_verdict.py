"""NBA forward 凍結判決經共用核心：只有「有效」先顯示判決／通知；單一測試壞咗只影響自己一行。"""
import json
from dataclasses import replace
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import nba_forward_tracker as tracker  # noqa: E402


def _active_3pm():
    """3PM_BB 2026-12-26 已停（停咗行自己嘅唯讀驗證）；呢度借佢嘅 spec 測未停嘅凍結路徑。"""
    return replace(_test('3PM_BB'), stopped=False)


def _test(name):
    return next(t for t in tracker.FORWARD_TESTS if t.test == name)


def _run(monkeypatch, tmp_path, tests, status=None, evaluate=None):
    rows, sent, reads = {}, [], []

    class Board:
        def row(self, key, *args, **kwargs):
            return {'key': key, **kwargs}

        def publish(self, domain, published, **kwargs):
            rows.clear()
            rows.update({r['key']: r for r in published})

    class Script:
        def status(self, *args):
            reads.append(1)
            if status is None:
                raise OSError('帳讀唔到')
            return status

        def evaluate(self, *args, **kwargs):
            return evaluate(*args, **kwargs)

    monkeypatch.setattr(tracker, '_forward_board', lambda: Board())
    report = tracker.check(ledger=tmp_path, analysis=tmp_path, reports=tmp_path, tests=tuple(tests),
                           loader=lambda _: Script(), notify=lambda k, m: sent.append((k, m)))
    return report, rows, sent, reads


def _write(path, payload):
    path.write_text(json.dumps(payload), encoding='utf-8')


_EDGE = {'experiment': 'EXP-20261218-09', 'test': 'SGM_EDGE', 'n_bets': 600, 'days': 20, 'roi': 0.05,
         'ci95': [0.01, 0.09], 'pass': True, 'progress': {'bets': 600, 'checkpoint': {'bets': 600}}}


def test_rc_contradictory_frozen_file_never_shows_pass(tmp_path, monkeypatch):
    rc = _test('RC')
    _write(tracker._frozen_file(rc, tmp_path), {'experiment': 'EXP-20261124-61', 'test': 'RC', 'n_legs': 1, 'days': 1,
                                                'complete': False, 'ci95': [0.1, 0.2], 'pass': True})
    report, rows, sent, reads = _run(monkeypatch, tmp_path, [rc])
    assert rows[rc.key]['status'] == 'error' and not rows[rc.key].get('verdict')
    assert [k for k, _ in sent] == ['forward-ready:recal_weekly:unverified']
    assert not any('PASS' in m for _, m in sent) and not reads


def test_f1000_pass_only_file_is_legacy_not_pass(tmp_path, monkeypatch):
    test = _test('F1000')
    _write(tracker._frozen_file(test, tmp_path), {'pass': True})
    report, rows, sent, _ = _run(monkeypatch, tmp_path, [test])
    assert '舊格式，未能重驗' in rows[test.key]['note'] and rows[test.key]['status'] == 'error'
    assert (tracker._frozen_file(test, tmp_path).read_text() == json.dumps({'pass': True}))   # 唔改檔


def test_mp_worse_without_ci_never_recommends_rollback(tmp_path, monkeypatch):
    mp, version = _test('MP'), 'nba_engine:ms2m3:c'
    _write(tracker._frozen_file(mp, tmp_path, version), {'test': 'MP', 'probability_model_id': version,
                                                         'verdict': 'worse', 'days': 30, 'n_bets': 610})
    status = {'MP': {'days': 3, 'bets': 20, 'ready': False, 'probability_model_id': version,
                     'checkpoint': {'days': 28, 'bets': 600}, 'versions': {}}}
    report, rows, sent, _ = _run(monkeypatch, tmp_path, [mp], status=status)
    assert rows[mp.key]['status'] == 'error' and not rows[mp.key].get('verdict')
    assert not any('建議退返' in m for _, m in sent)


def test_one_broken_frozen_file_does_not_stop_other_tests(tmp_path, monkeypatch):
    bb, edge = _active_3pm(), _test('SGM_EDGE')
    _write(tracker._frozen_file(bb, tmp_path), {'test': '3PM_BB', 'n_legs': 2000, 'days': 30,
                                                'ci95': [-0.01, 0.0], 'verdict': '建議上線'})   # 缺 primary_delta
    _write(tracker._frozen_file(edge, tmp_path), _EDGE)
    report, rows, sent, _ = _run(monkeypatch, tmp_path, [bb, edge])
    assert rows[bb.key]['status'] == 'error'
    assert rows[edge.key]['status'] == 'decided' and rows[edge.key]['count'] == 600
    assert 'forward-ready:sgm_edge' in [k for k, _ in sent]


def test_m3f_frozen_verdict_survives_ledger_failure(tmp_path, monkeypatch):
    m3, version = _test('M3F'), 'nba_engine:ms2m3:11111111:abc'
    _write(tracker._frozen_file(m3, tmp_path, version), {
        'experiment': 'EXP-20261203-01', 'test': 'M3F', 'probability_model_id': version, 'coefficient_version': version,
        'progress': {'days': 21, 'persist_player_games': 400, 'checkpoint': {'days': 21, 'persist_player_games': 400}},
        'n_legs': 5000, 'delta_new_minus_old': 0.01, 'ci95': [0.001, 0.02], 'persist_subset': {}, 'verdict': 'recommend_rollback'})
    report, rows, sent, _ = _run(monkeypatch, tmp_path, [m3])   # status 拋錯
    assert rows[m3.key]['status'] == 'error'
    frozen = rows[f'{m3.key}@{version}']
    assert frozen['status'] == 'decided' and frozen['count'] == 400
    assert f'forward-ready:minutes_m3:{version}' in [k for k, _ in sent]


def test_rc_frozen_board_uses_frozen_counts_without_reading_ledger(tmp_path, monkeypatch):
    rc = _test('RC')
    _write(tracker._frozen_file(rc, tmp_path), {'experiment': 'EXP-20261124-61', 'test': 'RC', 'n_legs': 13563, 'days': 14,
                                                'complete': True, 'ci95': [-0.002, 0.001], 'pass': False})
    report, rows, sent, reads = _run(monkeypatch, tmp_path, [rc])
    assert not reads and rows[rc.key]['count'] == 14 and rows[rc.key]['minimum'] == 14
    assert rows[rc.key]['status'] == 'decided' and report[rc.key]['flagged_legs'] == 13563


def test_unreadable_version_file_stays_visible(tmp_path, monkeypatch):
    sc = _test('SC')
    bad = tmp_path / 'EXP-20261129-10-SC-abcdef123456-result.json'
    bad.write_text('{', encoding='utf-8')
    status = {'SC': {'days': 1, 'bets': 2, 'ready': False, 'probability_model_id': 'nba_engine:ms2m3:x',
                     'checkpoint': {'days': 60, 'bets': 150}, 'versions': {}}}
    report, rows, sent, _ = _run(monkeypatch, tmp_path, [sc], status=status)
    assert rows[sc.key]['status'] == 'collecting'
    assert rows[f'{sc.key}@{bad.name}']['status'] == 'error' and '讀唔到' in rows[f'{sc.key}@{bad.name}']['note']
    assert bad.read_text() == '{'


def test_ds_reads_holm_family_without_ledger(tmp_path, monkeypatch):
    ds = _test('DS')
    _write(tracker._frozen_file(ds, tmp_path), {'experiment': 'EXP-20261202-03', 'test': 'DS', 'n_bets': 150, 'days': 30,
                                                'ci95': [-0.2, -0.05], 'holm_p': None, 'verdict': 'holm_pending'})
    _write(tmp_path / 'EXP-20261202-03-holm-result.json', {'adjusted': {'DS': 0.01}, 'eligible': ['DS']})
    report, rows, sent, reads = _run(monkeypatch, tmp_path, [ds])
    assert not reads and report[ds.key]['verdict'].startswith('✅ 建議上線剔走')
    assert [k for k, _ in sent] == ['forward-ready:disagree_ds:holm']


def test_new_invalid_result_is_not_notified_as_pass(tmp_path, monkeypatch):
    edge = _test('SGM_EDGE')
    status = {'SGM_EDGE': {'bets': 600, 'days': 20, 'ready': True, 'checkpoint': {'bets': 600}}}
    report, rows, sent, _ = _run(monkeypatch, tmp_path, [edge], status=status,
                                 evaluate=lambda *a, **k: {'SGM_EDGE': {'test': 'SGM_EDGE', 'pass': True, 'n_bets': 600}})
    assert rows[edge.key]['status'] == 'error' and [k for k, _ in sent] == ['forward-ready:sgm_edge:unverified']


def test_gap_and_missing_test_cannot_validate(tmp_path):
    fv, specs = tracker._fv()
    gap = {'test': 'GAP', 'value': .1, 'ci': [.01, .2], 'days': 30, 'n_rows': 1, 'verdict': 'signal'}
    assert not fv.check(gap, specs.NBA['GAP']).valid
    gap.update(n_rows=600, n_plus=300, n_minus=300, progress={'bets': 150})
    assert fv.check(gap, specs.NBA['GAP']).valid
    ast = {'days': 30, 'n_legs': 3000, 'primary_delta': 0., 'ci95': [0., .005], 'verdict': 'rejected', 'pass': True}
    assert not tracker._checked_result(_test('AST'), ast).valid


def test_pending_settlement_does_not_claim_later_days_excluded():
    note = tracker._blocked({'blocked_day': '2020-01-01', 'reason': 'pending_settlement'})
    assert '欠賽果結算' in note
    assert '之後嘅賽日全部未計' not in note


def test_frozen_h_gap_requires_test_identity_and_gap_counts_are_consistent():
    fv, specs = tracker._fv()
    h = {'days': 30, 'n_legs': 3205, 'primary_delta': -.1, 'ci95': [-.2, -.1],
         'verdict': 'rejected', 'pass': True}
    assert not fv.check(h, specs.NBA['H_GAP']).valid
    h['test'] = 'H_GAP'
    assert fv.check(h, specs.NBA['H_GAP']).valid
    gap = {'test': 'GAP', 'value': .1, 'ci': [.01, .2], 'days': 30, 'n_rows': 1,
           'n_plus': 300, 'n_minus': 300, 'progress': {'bets': 150}, 'verdict': 'signal'}
    assert not fv.check(gap, specs.NBA['GAP']).valid


def test_missing_identity_and_bad_checkpoint_cannot_break_board(tmp_path, monkeypatch):
    edge, rc = _test('SGM_EDGE'), _test('RC')
    bad = {**_EDGE, 'progress': {'checkpoint': {'bets': 'bad'}}}
    _write(tracker._frozen_file(edge, tmp_path), bad)
    _write(tracker._frozen_file(rc, tmp_path), {'experiment': 'EXP-20261124-61', 'test': 'RC', 'n_legs': 13563, 'days': 14,
                                                'complete': True, 'ci95': [-.002, .001], 'pass': False})
    report, rows, _, _ = _run(monkeypatch, tmp_path, [edge, rc])
    assert rows[edge.key]['status'] == 'error' and rows[rc.key]['status'] == 'decided'
    mp = _test('MP')
    payload = {'probability_model_id': 'model', 'primary_delta': -.1, 'verdict': 'worse', 'n_bets': 600, 'days': 28, 'ci95': [-.2, -.1], 'pass': True}
    assert not tracker._checked_result(mp, payload).valid


def test_sc_missing_test_identity_is_not_pass():
    sc = _test('SC')
    payload = {'probability_model_id': 'model', 'primary_delta': -.1, 'verdict': 'worse',
               'n_bets': 150, 'days': 60, 'ci95': [-.2, -.1], 'pass': True}
    assert not tracker._checked_result(sc, payload).valid
    payload['test'] = 'SC'
    assert tracker._checked_result(sc, payload).valid


def test_bad_frozen_progress_cannot_break_other_board_rows(tmp_path, monkeypatch):
    bb, edge = _active_3pm(), _test('SGM_EDGE')
    _write(tracker._frozen_file(bb, tmp_path), {'test': '3PM_BB', 'n_legs': 2036, 'days': 30,
           'primary_delta': -.1, 'ci95': [-.2, -.1], 'verdict': '建議上線',
           'progress': {'bets': 'bad', 'checkpoint': {'bets': 2000}}})
    _write(tracker._frozen_file(edge, tmp_path), _EDGE)
    _, rows, _, _ = _run(monkeypatch, tmp_path, [bb, edge])
    assert rows[bb.key]['status'] == 'error'
    assert rows[edge.key]['status'] == 'decided'


def test_frozen_progress_cannot_override_or_break_board(tmp_path, monkeypatch):
    edge = _test('SGM_EDGE')
    for progress in ({'bets': 1}, {'bets': 600, 'versions': 'bad'}):
        _write(tracker._frozen_file(edge, tmp_path), {**_EDGE, 'progress': progress})
        report, rows, sent, _ = _run(monkeypatch, tmp_path, [edge])
        assert rows[edge.key]['status'] == 'decided'
        assert rows[edge.key]['count'] == 600


def test_3pm_frozen_count_uses_judged_legs(tmp_path, monkeypatch):
    bb = _active_3pm()
    _write(tracker._frozen_file(bb, tmp_path), {'test': '3PM_BB', 'n_legs': 2036, 'days': 30,
        'primary_delta': -0.01, 'ci95': [-0.02, -0.001], 'verdict': '建議上線',
        'progress': {'bets': 1, 'checkpoint': {'bets': 2000}}})
    _, rows, _, _ = _run(monkeypatch, tmp_path, [bb])
    assert rows[bb.key]['count'] == 2036
