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
                                                'ci95': [-0.2, -0.05], 'p_one_sided': 0.0025, 'holm_p': None, 'verdict': 'holm_pending'})
    _write(tmp_path / 'EXP-20261202-03-holm-result.json', {'adjusted': {'DS': 0.01}, 'eligible': ['DS']})
    report, rows, sent, reads = _run(monkeypatch, tmp_path, [ds])
    assert not reads and report[ds.key]['verdict'].startswith('✅ 建議上線剔走')
    assert [k for k, _ in sent] == ['forward-ready:disagree_ds:holm']


def test_ds_family_file_from_another_batch_is_not_trusted(tmp_path, monkeypatch):
    """DS 原始 p 0.02 → Holm 0.08（未分到）；配咗另一批結果嘅 family 檔（0.009995）唔可以顯示建議上線。"""
    ds = _test('DS')
    frozen = {'experiment': 'EXP-20261202-03', 'test': 'DS', 'n_bets': 150, 'days': 30, 'ci95': [-0.20, -0.01],
              'p_one_sided': 0.02, 'holm_p': None, 'verdict': 'holm_pending'}
    _write(tracker._frozen_file(ds, tmp_path), frozen)
    family = tmp_path / 'EXP-20261202-03-holm-result.json'
    _write(family, {'adjusted': {'DS': 0.009995}, 'eligible': ['DS']})
    before = (tracker._frozen_file(ds, tmp_path).read_text(), family.read_text())
    report, rows, sent, _ = _run(monkeypatch, tmp_path, [ds])
    assert rows[ds.key]['status'] == 'error' and '未能核實' in rows[ds.key]['note']
    assert not any('建議上線' in m for _, m in sent) and [k for k, _ in sent] == ['forward-ready:disagree_ds:unverified']
    assert before == (tracker._frozen_file(ds, tmp_path).read_text(), family.read_text())   # 原檔不變
    _write(family, {'adjusted': {'DS': 0.08}, 'eligible': ['DS']})   # 正式 holm() 重算：4 × 0.02
    report, rows, sent, _ = _run(monkeypatch, tmp_path, [ds])
    assert report[ds.key]['verdict'].startswith('未有證據')
    # 缺原始 p 都未能核實
    _write(tracker._frozen_file(ds, tmp_path), {k: v for k, v in frozen.items() if k != 'p_one_sided'})
    report, rows, sent, _ = _run(monkeypatch, tmp_path, [ds])
    assert rows[ds.key]['status'] == 'error'


def test_unregistered_new_result_reports_ready_but_never_pass(tmp_path, monkeypatch):
    """V2_600 未登記判決 spec：評估器回傳矛盾 pass=true 都唔顯示 PASS、唔發判決通知。"""
    v2 = _test('V2_600')
    status = {'V2_600': {'ready': True, 'bets': 600, 'days': 30, 'checkpoint': {'bets': 600}}}
    bad = {'test': 'V2_600', 'n_bets': 600, 'roi': -1, 'ci95': [-1, -1], 'pass': True}
    report, rows, sent, _ = _run(monkeypatch, tmp_path, [v2], status=status, evaluate=lambda *a, **k: {'V2_600': bad})
    assert not report[v2.key].get('verdict') and rows[v2.key].get('verdict') is None
    assert rows[v2.key]['status'] == 'ready' and '未登記' in rows[v2.key]['note']
    assert [k for k, _ in sent] == [f'forward-ready:{v2.key}:unverified']
    assert not any('PASS' in m for _, m in sent)


def _insufficient(test, model, bets, days, **extra):
    live = {'n': bets, 'roi': 0.01, 'ci95': [0.0, 0.02]}
    sec = ({'live': {'bets': bets, 'roi': 0.01}, 'shadow': {'bets': 0, 'roi': None}} if test == 'SC'
           else {'roi': {'live': live, 'shadow': {'n': 0, 'roi': None, 'ci95': [None, None]}}})
    return {'experiment': 'EXP-X', 'test': test, 'probability_model_id': model, 'days': days, 'n_bets': bets,
            'primary_delta': None, 'ci95': [None, None], 'verdict': 'insufficient', 'secondary': sec, **extra}


def test_insufficient_sc_mp_is_shown_as_insufficient_not_broken(tmp_path, monkeypatch):
    for name, bets, days in (('SC', 180, 60), ('MP', 616, 28)):
        t, model = _test(name), 'nba_engine:ms2m3:c'
        res = _insufficient(name, model, bets, days)
        _write(tracker._frozen_file(t, tmp_path, model), res)
        status = {name: {'days': days, 'bets': bets, 'ready': True, 'probability_model_id': model,
                         'checkpoint': {'days': days, 'bets': bets}, 'versions': {}}}
        report, rows, sent, _ = _run(monkeypatch, tmp_path, [t], status=status)
        assert rows[t.key]['status'] == 'ready' and rows[t.key]['verdict'] == '樣本不足，未能判決'
        assert 'PASS' not in sent[0][1] and sent[0][0].endswith(model) and 'unverified' not in sent[0][0]
        # 再讀同一份凍結檔，結果一樣
        report, rows, _, _ = _run(monkeypatch, tmp_path, [t], status=status)
        assert rows[t.key]['verdict'] == '樣本不足，未能判決'


def test_fake_insufficient_still_broken(tmp_path):
    sc, fv_specs = _test('SC'), tracker._fv()[1]
    fake = _insufficient('SC', 'm', 180, 60)
    fake['secondary']['shadow']['roi'] = 0.02        # 兩邊都有 ROI = 唔係真樣本不足
    assert not tracker._checked_result(sc, fake).valid
    short = _insufficient('SC', 'm', 10, 60)          # live 樣本未夠
    assert not tracker._checked_result(sc, short).valid
    assert tracker._checked_result(sc, _insufficient('SC', 'm', 180, 60)).valid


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


def test_registered_results_survive_check_and_frozen_rerun(tmp_path, monkeypatch):
    cases = [
        ('V2_250', {'n_bets': 250, 'days': 10, 'roi': -.5, 'ci95': [-.7, -.3], 'stop': True, 'pass': False}, 'STOP'),
        ('FEATURED_V3_POINTS', {'n_bets': 150, 'days': 2, 'primary_delta': -.24, 'ci95': [-.3, -.1], 'verdict': 'recommend_rollback'}, '退回'),
        ('OU_SGM_OVER', {'progress': {'bets': 200, 'days': 10, 'checkpoint': {'bets': 200}}, 'roi': -.5, 'ci95': [-.6, -.4], 'frozen': True}, 'STOP'),
        ('OU_SGM_BUFFER', {'progress': {'bets': 100, 'days': 10, 'checkpoint': {'bets': 100}}, 'roi': -.1, 'ci95': [-.2, .1], 'frozen': True}, '只報結果'),
    ]
    for name, data, expected in cases:
        t = _test(name)
        result = {'test': name, **data}
        status = {name: {'ready': True, 'bets': data.get('n_bets', data.get('progress', {}).get('bets')), 'checkpoint': {'bets': 100}}}
        report, rows, sent, _ = _run(monkeypatch, tmp_path, [t], status=status, evaluate=lambda *a, **k: {name: result})
        if name == "FEATURED_V3_POINTS":  # 舊規則只接受已存在嘅凍結檔
            assert "缺少現役規則版本" in report[t.key]["error"]
        else:
            assert expected in report[t.key]['verdict']
            assert expected in sent[0][1] and 'ROI' in sent[0][1]
        _write(tracker._frozen_file(t, tmp_path), result)
        report, rows, sent, reads = _run(monkeypatch, tmp_path, [t])
        assert not reads and expected in report[t.key]['verdict']
        assert expected in sent[0][1]


def test_restored_specs_validate_boundaries_and_conflicts():
    cases = {
        'SGM_BUFFER': {'progress': {'bets': 100, 'days': 1}, 'roi': 0., 'ci95': [0., 0.]},
        'OU_SGM_LADBROKES': {'progress': {'bets': 100, 'days': 1}, 'roi': 0., 'ci95': [0., 0.], 'frozen': True},
        'OU_SGM_OVER': {'progress': {'bets': 200, 'days': 1}, 'roi': 0., 'ci95': [0., 0.], 'frozen': True},
        'DS_I': {'n_bets': 60, 'days': 1, 'roi': 0., 'ci95': [0., 0.], 'interim': True, 'verdict': 'report_only'},
        'SGM_AV': {'progress': {'bets': 100, 'days': 30}, 'avoid': {'n_bets': 0, 'roi': None, 'ci95': [None, None]},
                   'clean': {'n_bets': 1, 'roi': .1, 'ci95': [.1, .1]}, 'roi_diff_avoid_minus_clean': None, 'verdict': 'no_rule_change'},
        'FEATURED_V3_POINTS': {'n_bets': 150, 'days': 2, 'primary_delta': 0., 'ci95': [-.1, .1], 'verdict': 'continue'},
        'V2_250': {'n_bets': 250, 'days': 1, 'roi': 0., 'ci95': [-.1, 0.], 'stop': False, 'pass': False},
    }
    for name, data in cases.items():
        result = {'test': name, **data}
        test = _test(name)
        assert tracker._checked_result(test, result).valid == (name != 'FEATURED_V3_POINTS'), name
        assert not tracker._checked_result(test, {k: v for k, v in result.items() if k != ('progress' if 'progress' in data else 'ci95')}).valid, name
    v2 = {'test': 'V2_250', **cases['V2_250'], 'stop': True}
    assert not tracker._checked_result(_test('V2_250'), v2).valid
    v3 = {'test': 'FEATURED_V3_POINTS', **cases['FEATURED_V3_POINTS'], 'days': 1}
    assert not tracker._checked_result(_test('FEATURED_V3_POINTS'), v3).valid
    av = {'test': 'SGM_AV', **cases['SGM_AV'], 'verdict': 'recommend_avoid_rule'}
    assert not tracker._checked_result(_test('SGM_AV'), av).valid


def test_ou_sgm_reference_survives_first_and_frozen_rerun(tmp_path, monkeypatch):
    for name, bets in [('OU_SGM_BUFFER', 100), ('OU_SGM_OVER', 200), ('OU_SGM_LADBROKES', 100)]:
        test = _test(name)
        frozen = {'test': name, 'progress': {'bets': bets, 'days': 10}, 'cutoff': '2026-12-24',
                  'roi': -.4, 'ci95': [-.5, -.3], 'frozen': True}
        reference = {'cutoff': '2026-12-24', 'baseline_bets': 20, 'baseline_roi': 0.,
                     'roi_difference': -.4, 'difference_ci95': [-.5, -.3]}
        def evaluate(*args, **kwargs):
            return {name: {**frozen, 'baseline_reference': reference}}
        status = {name: {'ready': True, 'bets': bets}}
        for rerun in (False, True):
            path = tracker._frozen_file(test, tmp_path)
            if rerun:
                _write(path, frozen)
            report, _, sent, _ = _run(monkeypatch, tmp_path, [test], status=status, evaluate=evaluate)
            assert '同期 20 張' in sent[0][1]
            assert '差 -40.0pp' in sent[0][1]
            if rerun:
                assert json.loads(path.read_text()) == frozen


def test_ou_sgm_reference_cutoff_and_missing_are_safe(tmp_path, monkeypatch):
    test = _test('OU_SGM_BUFFER')
    frozen = {'test': test.test, 'progress': {'bets': 100, 'days': 10}, 'cutoff': '2026-12-24',
              'roi': -.4, 'ci95': [-.5, -.3], 'frozen': True}
    path = tracker._frozen_file(test, tmp_path)
    _write(path, frozen)
    for ref in (None, {'cutoff': '2026-12-25', 'baseline_bets': 20, 'baseline_roi': 0.,
                       'roi_difference': 1., 'difference_ci95': [1., 1.]}):
        def evaluate(*args, **kwargs):
            return {test.test: {**frozen, 'roi': 1., 'baseline_reference': ref}}
        report, _, sent, _ = _run(monkeypatch, tmp_path, [test], evaluate=evaluate)
        assert '同期參考暫缺' in sent[0][1]
        assert 'ROI -40.0pp' in sent[0][1]
        assert json.loads(path.read_text()) == frozen


def test_both_spec_versions_and_saved_history_survive_retry(tmp_path, monkeypatch):
    fv, specs = tracker._fv()
    rule = specs.rollback
    t = _test("FEATURED_V3_POINTS")
    path = tracker._frozen_file(t, tmp_path)
    base = dict(test=t.test, experiment=t.experiment, primary_delta=-.1, ci95=[-.2, -.05], n_bets=150, days=2)
    row = dict(key=t.key, experiment=t.experiment, metric="v3_minus_v2_roi", harm="below",
               commit=rule.MODEL_COMMIT, version=rule.MODEL_COMMIT, estimate=-.14, ci95=[-.18, -.1],
               corpus="test", date_range=["2026-01-01", "2026-12-23"])
    monkeypatch.setattr(rule, "load_history", lambda _: [row])
    saved = specs.freeze_featured(path, dict(base))
    original = path.read_bytes()
    monkeypatch.setattr(rule, "load_history", lambda _: [])
    assert saved["verdict"] == rule.ROLLBACK
    report, board, sent, reads = _run(monkeypatch, tmp_path, [t])
    assert not reads and "歷史 test" in board[t.key]["note"] and board[t.key]["verdict"] == rule.ROLLBACK and "建議撤回" in sent[0][1]
    assert path.read_bytes() == original
    altered = json.loads(original)
    altered["rollback_decision"]["history"]["version"] = "wrong"
    assert not fv.check(altered, specs.NBA[t.test]).valid
    legacy = dict(base, frozen_spec=specs.NBA[t.test].previous.version, verdict="recommend_rollback")
    _write(path, legacy)
    original = path.read_bytes()
    report, board, sent, reads = _run(monkeypatch, tmp_path, [t])
    assert not reads and "建議得分緩衝退回 0.5" in sent[0][1] and path.read_bytes() == original
