"""EXP-20261109-04: the NBA forward tracker and the frozen evaluation script it drives."""
import importlib.util
from dataclasses import replace
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import nba_forward_tracker as tracker  # noqa: E402


def test_registered_child_timeout_does_not_block_other_tracking(monkeypatch):
    import subprocess
    called = []
    def timeout(*args, **kwargs):
        called.append(kwargs['timeout'])
        raise subprocess.TimeoutExpired(args[0], kwargs['timeout'])
    monkeypatch.setattr(tracker.subprocess, 'run', timeout)
    assert 'TimeoutExpired' in tracker._registered_progress(lambda *args: None)[0][2]['error']
    assert called == [600]


def test_registered_arm_reports_blind_progress_and_notifies_ready(monkeypatch):
    sha = 'a' * 64
    counts = {'legs': 3205, 'games': 100, 'days': 30, 'excluded': {}}
    monkeypatch.setattr(tracker, '_registered_child', lambda: {
        'arms': {'nba-test': {'sha': sha, 'N': 3205, 'min_days': 30}}, 'rejected': [],
        'statuses': {'nba-test': {'arm_id': 'nba-test', 'manifest_sha256': sha,
                                  'outcomes_visible': False, 'state': 'ready', 'counts': counts}}})
    sent = []
    rows = tracker._registered_progress(lambda key, message: sent.append((key, message)))
    assert rows[0][2]['counts'] == counts
    assert len(sent) == 1 and sent[0][0].startswith('forward-ready:learn_nba-test_')


def test_registered_child_captures_judge_result_and_exception(monkeypatch, capsys):
    from types import SimpleNamespace
    arms = {aid: {'manifest': {'dsl': {'N': 3205, 'min_days': 30}}, 'manifest_sha256': 'a' * 64} for aid in ('a', 'b')}
    def main(args):
        if args[0] == 'status':
            return {'state': 'ready'}
        if args[-1] == 'b':
            raise ValueError('broken judge')
        return {'state': 'evaluated', 'evaluations': {'a': {'verdict': 'PASS'}}}
    monkeypatch.setitem(sys.modules, 'nba_registered_forward', SimpleNamespace(registered=lambda: (arms, [], None), main=main))
    monkeypatch.setitem(sys.modules, 'hypothesis_judge', SimpleNamespace(control_root=lambda: Path('/nonexistent-fixture')))
    monkeypatch.setattr(sys, 'argv', ['child', '/tmp'])
    exec(tracker._REGISTERED_CHILD, {})
    result = json.loads(capsys.readouterr().out)
    assert result['judgments']['a']['evaluations']['a']['verdict'] == 'PASS'
    assert result['judgments']['b'] == {'state': 'error', 'detail': 'ValueError: broken judge'}


def test_registered_arm_forward_board_includes_pause(tmp_path, monkeypatch):
    from types import SimpleNamespace
    forward_board = tracker._forward_board()
    sha = 'a' * 64
    monkeypatch.setattr(tracker, 'FORWARD_TESTS', ())
    monkeypatch.setattr(tracker, '_registered_child', lambda: {
        'arms': {'nba-test': {'sha': sha, 'N': 3205, 'min_days': 30}}, 'rejected': [],
        'statuses': {'nba-test': {'arm_id': 'nba-test', 'manifest_sha256': sha,
                                  'outcomes_visible': False, 'state': 'paused',
                                  'counts': {'legs': 0, 'games': 0, 'days': 0, 'excluded': {}},
                                  'sources': {'offline': ['witness']}}}})
    monkeypatch.setattr(tracker, '_registered_cached_and_start', lambda **kwargs: tracker._registered_progress(lambda *a: None))
    published = []
    fake = SimpleNamespace(row=forward_board.row, publish=lambda domain, rows, **kw: published.extend(rows))
    monkeypatch.setattr(tracker, '_forward_board', lambda: fake)
    tracker.check(ledger=tmp_path, analysis=tmp_path, reports=tmp_path,
                  notify=lambda *a: None, tests=tracker.FORWARD_TESTS)
    assert len(published) == 1 and published[0]['status'] == 'error'
    assert 'witness' in published[0]['note']


def test_registered_judgment_and_error_reach_board(tmp_path, monkeypatch):
    from types import SimpleNamespace
    fb = tracker._forward_board()
    sha = 'a' * 64
    base = {'arm_id': 'a', 'manifest_sha256': sha, 'outcomes_visible': False, 'state': 'ready',
            'counts': {'legs': 3205, 'games': 100, 'days': 30, 'excluded': {}}}
    data = {'arms': {'a': {'sha': sha, 'N': 3205, 'min_days': 30}}, 'statuses': {'a': base}, 'rejected': []}
    monkeypatch.setattr(tracker, 'FORWARD_TESTS', ())
    monkeypatch.setattr(tracker, '_registered_child', lambda: data)
    monkeypatch.setattr(tracker, '_registered_cached_and_start', lambda **kwargs: tracker._registered_progress(lambda *a: None))
    published = []
    monkeypatch.setattr(tracker, '_forward_board', lambda: SimpleNamespace(row=fb.row, publish=lambda domain, rows, **kw: published.extend(rows)))
    data['judgments'] = {'a': {'state': 'evaluated', 'evaluations': {'a': {'verdict': 'PASS', 'reason': 'paper_improvement_kelvin_decides',
        'statistics': {'delta_logloss': -.02, 'ci_95': [-.03, -.01]}, 'holm': {'p_holm': .01},
        'market': {'legs': 100, 'coverage': .5, 'a_minus_market_logloss': .02, 'b_minus_market_logloss': 0}}}}}
    tracker.check(ledger=tmp_path, analysis=tmp_path, reports=tmp_path, notify=lambda *a: None, tests=())
    row = published.pop()
    assert row['status'] == 'decided' and row['verdict'] == 'PASS'
    assert all(s in row['note'] for s in ('-0.02', '[-0.03, -0.01]', '0.01', '100 腿', '覆蓋率 0.5'))
    data['judgments'] = {'a': {'state': 'error', 'detail': 'judge broke'}}
    tracker.check(ledger=tmp_path, analysis=tmp_path, reports=tmp_path, notify=lambda *a: None, tests=())
    assert published[0]['status'] == 'error' and 'judge broke' in published[0]['note']


def test_registered_child_runs_in_background_and_returns_cached_progress(tmp_path, monkeypatch):
    import json
    from datetime import datetime, timezone
    monkeypatch.setattr(tracker, '_tracker_folder', lambda: tmp_path)
    cached = [['arm', {'sha': 'a' * 64, 'N': 3205, 'min_days': 30},
               {'state': 'collecting', 'counts': {'legs': 1, 'games': 1, 'days': 1}}]]
    now = datetime(2026, 12, 10, tzinfo=timezone.utc)
    (tmp_path / 'tracker-cache.json').write_text(json.dumps({'at': now.isoformat(), 'ok': True, 'entries': cached}))
    launched = []
    monkeypatch.setattr(tracker.subprocess, 'Popen', lambda *a, **kw: launched.append((a, kw)))
    monkeypatch.setattr(tracker, '_registered_child', lambda *a, **k: (_ for _ in ()).throw(AssertionError('must not wait')))
    assert tracker._registered_cached_and_start(now=now) == cached
    assert len(launched) == 1 and launched[0][1]['start_new_session']

REPO = HERE.parents[4]
SCRIPT = REPO / "docs/experiments/patches/nba_forward_mt/evaluate.py"


def _script():
    spec = importlib.util.spec_from_file_location("nba_forward_mt_eval", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeScript:
    def __init__(self, ready):
        self.ready, self.evaluated = ready, []

    def status(self, ledger, analysis):
        return {"M": {"ready": self.ready, "days": 3, "flagged_legs": 10,
                      "checkpoint": {"days": 21, "flagged_legs": 800}},
                "T": {"ready": False, "events": 1, "event_legs": 2,
                      "checkpoint": {"events": 60, "event_legs": 200}}}

    def evaluate(self, ledger, analysis, reports, only=None):
        self.evaluated.append(only)
        return {only: {"pass": False, "n_flagged": 900, "n_legs": 2000,
                       "primary_delta_resid": -0.01, "ci95": [-0.03, 0.01]}}


def test_registry_covers_both_tests():
    assert {t.test for t in tracker.FORWARD_TESTS} == {"NEW_BASE_60", "ABSENCE_BASE_60", "FEATURED_BACKFILL", "3PM_BB", "M", "T", "F250", "F1000", "FU_AVG", "FU_EDGE", "S2", "V2_250", "V2_600", "RC", "MP", "SC", "SR", "M2F", "M3F", "AST", "FG3", "DS", "DS_I", "SGM_AV", "LS", "BP", "GAP", "LBE", "SBE", "BR3", "BR4", "H_GAP", "H_MIDBAND", "SGM_EDGE", "FEATURED_V2_ROLLBACK", "FEATURED_V3_POINTS", "SGM_BUFFER", "OU_SGM_BUFFER", "OU_SGM_LADBROKES", "OU_SGM_OVER"}
    for t in tracker.FORWARD_TESTS:
        assert (REPO / t.script).is_file()


def test_shadow_checkpoint_notifies_and_publishes(tmp_path, monkeypatch):
    test = tracker.ForwardTest('shadow_buffer_500', '緩衝 shadow 中期', 'EXP-20261214-05',
                               'docs/experiments/patches/nba_strategy/forward_eval.py', 'BUF500', '中期只報')
    sent, published = [], []
    class Script:
        def status(self, ledger, analysis):
            return {'BUF500': {'ready': True, 'bets': 500, 'checkpoint': {'bets': 500}}}
        def evaluate(self, ledger, analysis, reports, only=None):
            return {only: {'test': only, 'interim': True, 'stop': True, 'n_bets': 500,
                           'baseline_bets': 800, 'days': 60, 'primary_delta': -.1, 'ci95': [-.15, -.06]}}
    class Board:
        def row(self, *args, **kwargs):
            return {'key': args[0], **kwargs}
        def publish(self, domain, rows, **kwargs):
            published.extend(rows)
    monkeypatch.setattr(tracker, '_forward_board', lambda: Board())
    tracker.check(ledger=tmp_path, analysis=tmp_path, reports=tmp_path, tests=(test,),
                  loader=lambda _: Script(), notify=lambda key, message: sent.append((key, message)))
    # 未登記規格：只報夠數，唔顯示判決。
    assert sent[0][0] == 'forward-ready:shadow_buffer_500:unverified' and '判決：' not in sent[0][1]
    assert '未登記' in published[0]['note']


def test_not_ready_never_evaluates_or_notifies(tmp_path):
    fake, sent = FakeScript(False), []
    tracker.check(ledger=tmp_path, analysis=tmp_path, reports=tmp_path,
                  notify=lambda k, m: sent.append(k), loader=lambda s: fake)
    assert sent == [] and fake.evaluated == []


def test_ready_evaluates_once_and_notifies(tmp_path):
    fake, sent = FakeScript(True), []
    report = tracker.check(ledger=tmp_path, analysis=tmp_path, reports=tmp_path,
                           notify=lambda k, m: sent.append((k, m)), loader=lambda s: fake,
                           tests=tuple(replace(t, stopped=False) for t in tracker.FORWARD_TESTS))
    assert fake.evaluated == ["M"]
    # M 未登記規格：只報夠數通知，唔顯示判決。
    assert [k for k, _ in sent] == ["forward-ready:minutes_risk:unverified"]
    assert "上唔上線係你決定" in sent[0][1] and "判決：" not in sent[0][1]
    assert "未登記" in report["minutes_risk"]["spec_note"]


def test_loader_failure_is_reported_not_raised(tmp_path):
    def boom(_):
        raise OSError("missing")
    report = tracker.check(ledger=tmp_path, analysis=tmp_path, reports=tmp_path,
                           notify=lambda k, m: None, loader=boom)
    assert all("error" in v for k, v in report.items() if k not in {t.key for t in tracker.FORWARD_TESTS if t.stopped})


def test_evaluation_error_does_not_block_later_test_or_board(tmp_path, monkeypatch):
    tests = tracker.FORWARD_TESTS[:2]
    published, sent = [], []
    class Script:
        def status(self, ledger, analysis):
            return {t.test: {"ready": True, "days": 30, "flagged_legs": 3000,
                             "checkpoint": {"days": 30, "flagged_legs": 3000}} for t in tests}
        def evaluate(self, ledger, analysis, reports, only=None):
            if only == 'AST':
                raise ValueError('bad locked JSON')
            return {only: {"test": only, "verdict": "undecided", "n_legs": 3000, "days": 30,
                           "primary_delta": 0.0, "ci95": [-0.02, 0.02], "sides": {}}}
    class Board:
        def row(self, *args, **kwargs):
            return {"key": args[0], **kwargs}
        def publish(self, domain, rows, **kwargs):
            published.extend(rows)
    monkeypatch.setattr(tracker, '_forward_board', lambda: Board())
    report = tracker.check(ledger=tmp_path, analysis=tmp_path, reports=tmp_path, tests=tests,
                           loader=lambda _: Script(), notify=lambda key, msg: sent.append(key))
    assert 'bad locked JSON' in report[tests[0].key]['error']
    assert report[tests[1].key]['verdict'] == 'UNDECIDED'
    assert sent == [f'forward-ready:{tests[1].key}']
    assert len(published) == 2 and published[0]['status'] == 'error'



def test_stopped_arms_only_read_frozen_results(tmp_path, monkeypatch):
    tests = tuple(t for t in tracker.FORWARD_TESTS if t.test in ("M", "T"))
    for t in tests:
        (tmp_path / f"EXP-20261109-04-{t.test}-result.json").write_text(json.dumps({
            "experiment": "EXP-20261109-04", "test": t.test,
            "progress": {"days": 21, "flagged_legs": 2595, "events": 60, "event_legs": 225, "ready": True,
                         "checkpoint": {"days": 21, "flagged_legs": 800} if t.test == "M" else {"events": 60, "event_legs": 200}},
            "pass": False}))
    sent = []
    report = tracker.check(ledger=tmp_path, analysis=tmp_path, reports=tmp_path, tests=tests,
                           loader=lambda _: (_ for _ in ()).throw(AssertionError("loaded")),
                           notify=lambda *args: sent.append(args))
    assert not sent
    assert all(report[t.key]["frozen_result"]["pass"] is False for t in tests)
    for t in tests:
        row = tracker._board_row(tracker._forward_board(), t, report[t.key])
        assert row["status"] == "stop" and row["note"] == "REJECT，Kelvin 2026-12-08"
    (tmp_path / "EXP-20261109-04-M-result.json").unlink()
    report = tracker.check(ledger=tmp_path, analysis=tmp_path, reports=tmp_path, tests=tests,
                           loader=lambda _: (_ for _ in ()).throw(AssertionError("loaded")),
                           notify=lambda *args: sent.append(args))
    assert "frozen_error" in report["minutes_risk"] and not sent

def test_script_ignores_rows_before_forward_start(tmp_path):
    ev = _script()
    ledger = tmp_path / "ledger"
    ledger.mkdir()
    row = {"row_type": "settlement", "target_date": "2026-11-08", "game_tag": "A_B",
           "player": "X Y", "market": "pts", "line": 10, "outcome": "hit", "y": 1}
    (ledger / "2026-11-08.jsonl").write_text(json.dumps(row) + "\n")
    (ledger / "2026-11-10.jsonl").write_text(json.dumps(dict(row, target_date="2026-11-09")) + "\n")
    assert ev.outcomes(ev.load(ledger)) == {}


def test_script_refuses_to_evaluate_before_checkpoint(tmp_path):
    ev = _script()
    (tmp_path / "ledger").mkdir()
    out = ev.evaluate(tmp_path / "ledger", tmp_path, tmp_path / "reports")
    assert out["M"]["status"] == "not_ready" and out["T"]["status"] == "not_ready"
    assert not (tmp_path / "reports").exists()


def test_line_pick_prefers_price_nearest_190_after_news():
    ev = _script()
    from datetime import datetime, timezone
    t0 = datetime(2026, 11, 10, 1, tzinfo=timezone.utc)
    t1 = datetime(2026, 11, 10, 3, tzinfo=timezone.utc)
    obs = [(t0, 20.0, 1.90), (t1, 20.0, 1.60), (t1, 25.0, 2.10)]
    base = ("d", "g", "p", "pts")
    y = {base + (20.0,): 1, base + (25.0,): 0}
    leg = ev.pick_line(obs, y, base, after=t1)
    assert leg == {"line": 25.0, "price": 2.10, "y": 0}
    assert ev.pick_line(obs, y, base)["price"] == 2.10  # closing prices when no news time


# ── EXP-20261110-01 大細盤精選 looks ─────────────────────────────────────────────

def _featured_rows(n, won_every=2, price=1.9):
    return [{"id": f"nba:2026-11-{11 + i // 8:02d}:G{i}:featured", "day": f"2026-11-{11 + i // 8:02d}",
             "tracking_kind": "featured", "odds": price, "state": "won" if i % won_every == 0 else "lost",
             "legs": [{"side": "under" if i % 3 else "over"}]} for i in range(n)]


def test_featured_looks_are_registered_and_judge_exactly_the_first_n(tmp_path):
    ev = _load_featured()
    assert {t.test for t in tracker.FORWARD_TESTS} >= {"F250", "F1000"}
    rows = _featured_rows(300)
    assert ev.status(rows=rows)["F250"]["ready"] and not ev.status(rows=rows)["F1000"]["ready"]
    out = ev.evaluate(out_dir=tmp_path, rows=rows)
    assert out["F250"]["n_bets"] == 250 and out["F250"]["pass"] is False
    assert out["F1000"]["status"] == "not_ready"
    # frozen: a later call reads the file, it never re-judges on more data
    again = ev.evaluate(out_dir=tmp_path, rows=_featured_rows(300, won_every=1))
    assert again["F250"]["roi"] == out["F250"]["roi"]


def test_featured_interim_stops_only_when_clearly_losing(tmp_path):
    ev = _load_featured()
    losing = ev.judge("F250", _featured_rows(250, won_every=5))   # 20% at 1.9 => about -62%
    assert losing["stop"] is True and losing["pass"] is False
    final = ev.judge("F1000", _featured_rows(1000, won_every=1))
    assert final["pass"] is True
    msg = tracker._numbers(next(t for t in tracker.FORWARD_TESTS if t.test == "F250"), losing)
    assert msg.startswith("250 注") and "ROI" in msg and "STOP" in tracker._verdict(losing)


def _load_featured():
    return tracker._load("docs/experiments/patches/nba_featured/evaluate.py")


def test_recal_tracker_numbers_summary_and_check(tmp_path):
    test = next(t for t in tracker.FORWARD_TESTS if t.test == "RC")
    result = {"experiment": "EXP-20261124-61", "test": "RC", "complete": True,
              "n_legs": 10000, "days": 14, "logloss": {"pub": 0.5, "rw": 0.49},
              "primary_delta": -0.01, "ci95": [-0.02, -0.001], "pass": True,
              "secondary": {"rw_minus_mkt": {"delta": 0.002}}, "interrupted": "2026-12-10"}
    msg = tracker._numbers(test, result)
    assert "10000 腿、14 日" in msg and "-0.0100 [-0.0200, -0.0010]" in msg
    assert "RW − 純市場 +0.0020" in msg and "2026-12-10 換咗模型" in msg

    class Recal:
        def status(self, ledger, analysis):
            return {"RC": {"days": 14, "flagged_legs": 10000, "checkpoint": {"days": 14, "flagged_legs": 10000}, "ready": True}}
        def evaluate(self, ledger, analysis, reports, only=None):
            assert only == "RC"
            return {only: result}

    sent = []
    report = tracker.check(ledger=tmp_path, analysis=tmp_path, reports=tmp_path,
                           notify=lambda k, m: sent.append((k, m)), tests=(test,), loader=lambda _: Recal())
    assert sent[0][0] == "forward-ready:recal_weekly" and "PASS" in sent[0][1]
    # Other registered tests are represented as errors for the complete summary.
    complete = {t.key: {"error": "not loaded"} for t in tracker.FORWARD_TESTS}
    complete.update(report)
    assert "14/14 日、10000/10000 腿 ✅" in tracker.summary_line(complete)


def test_mp_progress_and_verdict():
    test = next(t for t in tracker.FORWARD_TESTS if t.test == "MP")
    progress = {"days": 12, "bets": 250, "checkpoint": {"days": 28, "bets": 600}, "ready": False}
    assert "12/28 日、250/600 注" in tracker.summary_line({test.key: progress, **{t.key: {"error": "x"} for t in tracker.FORWARD_TESTS if t != test}})
    assert tracker._verdict({"test": "MP", "verdict": "worse"}) == "建議退返舊 MS"
    row = tracker._board_row(tracker._forward_board(), test, progress)
    assert row["count"] == 12 and row["minimum"] == 28 and row["unit"] == "日"


def test_s2_frozen_verdict_shows_decided_on_board():
    test = next(t for t in tracker.FORWARD_TESTS if t.test == "S2")
    fb = tracker._forward_board()
    cp = {"days": 28, "flagged_legs": 300}
    decided = tracker._board_row(fb, test, {"days": 30, "flagged_legs": 320, "checkpoint": cp,
                                            "ready": True, "verdict": "✅ PASS（訊號成立）"})
    assert decided["status"] == "decided" and decided["verdict"] == "✅ PASS（訊號成立）"
    ready = tracker._board_row(fb, test, {"days": 30, "flagged_legs": 320, "checkpoint": cp, "ready": True})
    assert ready["status"] == "ready"
    interim = next(t for t in tracker.FORWARD_TESTS if t.test == "F250")
    row = tracker._board_row(fb, interim, {"bets": 260, "checkpoint": {"bets": 250}, "ready": True,
                                           "verdict": "➡️ 繼續（中期唔判 PASS）"})
    assert row["status"] == "ready"


def test_summary_and_verdicts_cover_sgm_return_and_m2():
    """Sol 2026-12-03：SR／M2F 唔可以跌落「宗數」分支（KeyError 'events'），判決要顯示啱。"""
    report = {t.key: {"days": 3, "bets": 10, "persist_player_games": 5, "events": 0, "event_legs": 0, "flagged_legs": 0,
                      "checkpoint": {"days": 30, "bets": 100, "persist_player_games": 400, "events": 1, "event_legs": 1, "flagged_legs": 1}}
              for t in tracker.FORWARD_TESTS}
    line = tracker.summary_line(report)
    assert "EXP-20261202-01 SR 3/30 日、10/100 注" in line and "持續傷缺 5/400 場次" in line
    assert tracker._verdict({"test": "SR", "verdict": "bring_back"}).startswith("✅ 建議復出")
    assert tracker._verdict({"test": "M2F", "verdict": "recommend_rollback"}).startswith("⚠️ 建議退回")
    assert tracker._verdict({"test": "M2F", "verdict": "keep"}) == "維持 M2"


def test_ladbrokes_verdict_and_numbers_render():
    test = next(t for t in tracker.FORWARD_TESTS if t.test == "GAP")
    result = {"test": "GAP", "verdict": "no_signal", "value": -0.01, "ci": [-0.05, 0.03], "ci_level": 0.9667, "n_rows": 900, "days": 30}
    assert tracker._verdict(result) == "價差唔係訊號"
    assert "900 腿" in tracker._numbers(test, result) and "96.7%" in tracker._numbers(test, result)


def test_disagree_group_loads_once_and_timeout_isolated(tmp_path, monkeypatch, capsys):
    from types import SimpleNamespace
    tests = tuple(t for t in tracker.FORWARD_TESTS if t.test in ('DS', 'AV_H1', 'SGM_AV'))
    calls = []
    class Module:
        def _cache(self): return {}
        def load_ledger(self, ledger): calls.append('ledger'); return {}
        def featured_records(self): calls.append('records'); return []
        def build_rows(self, data, records): return []
        def _sgm_days(self, ledger, analysis): calls.append('sgm'); return []
        def status(self, *args, **kwargs): return {t.test: {'ready': False} for t in tests}
        def evaluate(self, *args, **kwargs): calls.append('evaluate'); return {}
    module = Module()
    def loader(script): return module
    monkeypatch.setattr(tracker, '_load', loader)
    monkeypatch.setattr(tracker, '_forward_board', lambda: SimpleNamespace(publish=lambda *a: None, row=lambda *a, **k: {}))
    tracker.check(ledger=tmp_path, analysis=tmp_path, reports=tmp_path, notify=lambda *a: None, tests=tests, loader=loader)
    assert calls == ['ledger', 'records', 'sgm', 'evaluate']
    def timeout(): raise TimeoutError('slow')
    module.featured_records = timeout
    report = tracker.check(ledger=tmp_path, analysis=tmp_path, reports=tmp_path, notify=lambda *a: None, tests=tests, loader=loader)
    assert all(report[t.key]['status'] == 'skipped: timeout' for t in tests)
    assert 'WARNING' in capsys.readouterr().out


def test_evaluation_not_ready_never_notifies(tmp_path, monkeypatch):
    from types import SimpleNamespace
    test = next(t for t in tracker.FORWARD_TESTS if t.test == 'DS')
    class Script:
        def status(self, *args):
            return {'DS': {'ready': True, 'bets': 150, 'checkpoint': {'bets': 150}}}
        def evaluate(self, *args, **kwargs):
            return {'DS': {'status': 'not_ready', 'bets': 149}}
    monkeypatch.setattr(tracker, '_forward_board', lambda: SimpleNamespace(publish=lambda *a: None, row=lambda *a, **k: {}))
    sent = []
    report = tracker.check(ledger=tmp_path, analysis=tmp_path, reports=tmp_path, tests=(test,),
                           loader=lambda _: Script(), notify=lambda *args: sent.append(args))
    assert not sent and not report[test.key]['ready']
    assert report[test.key]['evaluation']['bets'] == 149


def test_m3_summary_and_board_counts(monkeypatch):
    test = next(t for t in tracker.FORWARD_TESTS if t.test == 'M3F')
    monkeypatch.setattr(tracker, 'FORWARD_TESTS', [test])
    item = {'days': 4, 'persist_player_games': 30, 'checkpoint': {'days': 21, 'persist_player_games': 400}, 'coefficient_version': '12345678'}
    assert '30/400' in tracker.summary_line({test.key: item})
    class Board:
        def row(self, *args, **kwargs):
            return kwargs
    row = tracker._board_row(Board(), test, item)
    assert row['count'] == 30 and row['minimum'] == 400 and '12345678' in row['note']


def test_m3_evaluation_isolates_coefficient_versions(tmp_path, monkeypatch):
    path = REPO / 'docs/experiments/patches/nba_minutes_m3_forward/evaluate.py'
    spec = importlib.util.spec_from_file_location('m3_eval_test', path)
    ev = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ev)
    monkeypatch.setattr(ev, '_verified_settlement', lambda row: True)
    day = '2026-12-03'
    base = {'target_date': day, 'game_tag': 'A_B', 'player': 'Player', 'market': 'pts', 'line': 10}
    obs = {**base, 'row_type': 'model_obs', 'snapshot_role': 'production', 'post_tip': False,
           'recorded_at': '01', 'p_ms2_m2': .4, 'p_ms4': .5, 'first_game_out_pool': 30}
    settlement = {**base, 'row_type': 'settlement', 'outcome': 'hit'}
    rows = [{**obs, 'probability_model_id': f'nba_engine:ms2m3:{v}:abc'} for v in ('11111111', '22222222')]
    (tmp_path / f'{day}.jsonl').write_text('\n'.join(json.dumps(r) for r in [*rows, settlement]))
    assert len(ev.rows(tmp_path, 'nba_engine:ms2m3:11111111:abc')) == 1
    assert len(ev.rows(tmp_path, 'nba_engine:ms2m3:11111111:abd')) == 0     # 同 sha、其餘係數唔同 = 另一段
    assert len(ev.rows(tmp_path, 'nba_engine:ms2m3:33333333:abc')) == 0




def _arm_entry():
    return ['arm', {'sha': 'a' * 64, 'N': 3205, 'min_days': 30}, {'state': 'collecting', 'counts': {'legs': 9, 'games': 9, 'days': 1}}]


def test_scan_timeout_keeps_arms_visible_as_errors(tmp_path, monkeypatch):
    import json
    tracker._write_cache(tmp_path, {'at': 'T0', 'ok': True, 'entries': [_arm_entry()]})
    monkeypatch.setattr(tracker, '_registered_progress',
                        lambda notify: [('registry', {'sha': '0' * 64}, {'error': 'TimeoutExpired: 600'})])
    tracker._scan_and_cache(tmp_path, lambda *a: None, 'T1')
    data = json.loads((tmp_path / 'tracker-cache.json').read_text())
    assert data['ok'] is False
    arm = [e for e in data['entries'] if e[0] == 'arm'][0]
    assert arm[2]['state'] == 'error' and 'TimeoutExpired' in arm[2]['error']


def test_missing_stale_cache_and_worker_failure_show_errors(tmp_path, monkeypatch):
    from datetime import datetime, timezone, timedelta
    monkeypatch.setattr(tracker, '_tracker_folder', lambda: tmp_path)
    def no_worker(*a, **k): raise OSError('no fork')
    monkeypatch.setattr(tracker.subprocess, 'Popen', no_worker)
    now = datetime(2026, 12, 10, tzinfo=timezone.utc)
    first = tracker._registered_cached_and_start(now=now)
    assert any(e[0] == 'registry' and '未有' in e[2]['error'] for e in first)
    assert any('worker' in e[2]['error'] for e in first)
    tracker._write_cache(tmp_path, {'at': (now - timedelta(hours=48)).isoformat(), 'ok': True, 'entries': [_arm_entry()]})
    stale = tracker._registered_cached_and_start(now=now)
    assert [e for e in stale if e[0] == 'arm'][0][2]['state'] == 'error'


def test_unreplaced_cache_after_launch_and_naive_time_are_errors(tmp_path, monkeypatch):
    import json
    from datetime import datetime, timezone, timedelta
    monkeypatch.setattr(tracker, '_tracker_folder', lambda: tmp_path)
    monkeypatch.setattr(tracker.subprocess, 'Popen', lambda *a, **k: None)
    now = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)
    tracker._write_cache(tmp_path, {'at': (now - timedelta(hours=10)).isoformat(), 'ok': True, 'entries': [_arm_entry()]})
    (tmp_path / 'tracker-launch.json').write_text(json.dumps({'at': (now - timedelta(hours=5)).isoformat()}))
    rows = tracker._registered_cached_and_start(now=now)
    assert [e for e in rows if e[0] == 'arm'][0][2]['state'] == 'error'
    tracker._write_cache(tmp_path, {'at': '2026-12-10T00:00:00', 'ok': True, 'entries': [_arm_entry()]})
    rows = tracker._registered_cached_and_start(now=now)
    assert [e for e in rows if e[0] == 'arm'][0][2]['state'] == 'error'


def test_worker_failure_marks_arms_error(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    monkeypatch.setattr(tracker, '_tracker_folder', lambda: tmp_path)
    now = datetime(2026, 12, 10, tzinfo=timezone.utc)
    tracker._write_cache(tmp_path, {'at': now.isoformat(), 'ok': True, 'entries': [_arm_entry()]})
    def no_worker(*a, **k): raise OSError('no fork')
    monkeypatch.setattr(tracker.subprocess, 'Popen', no_worker)
    rows = tracker._registered_cached_and_start(now=now)
    assert [e for e in rows if e[0] == 'arm'][0][2]['state'] == 'error'


def test_retries_do_not_reset_missing_result_clock_and_bad_arm_rejected(tmp_path, monkeypatch):
    import json
    from datetime import datetime, timezone, timedelta
    monkeypatch.setattr(tracker, '_tracker_folder', lambda: tmp_path)
    monkeypatch.setattr(tracker.subprocess, 'Popen', lambda *a, **k: None)
    t0 = datetime(2026, 12, 10, tzinfo=timezone.utc)
    tracker._write_cache(tmp_path, {'at': t0.isoformat(), 'ok': True, 'entries': [_arm_entry()]})
    tracker._registered_cached_and_start(now=t0 + timedelta(hours=1))           # launch 1, never writes
    for hours in (2, 2.5, 3, 3.5):                                               # frequent retries
        rows = tracker._registered_cached_and_start(now=t0 + timedelta(hours=hours))
    assert [e for e in rows if e[0] == 'arm'][0][2]['state'] == 'error'
    assert json.loads((tmp_path / 'tracker-launch.json').read_text())['at'] == (t0 + timedelta(hours=1)).isoformat()
    tracker._write_cache(tmp_path, {'at': t0.isoformat(), 'ok': True, 'entries': [['arm', {}, {'state': 'collecting'}]]})
    rows = tracker._registered_cached_and_start(now=t0 + timedelta(hours=1))
    assert all(e[0] == 'registry' for e in rows)


def test_malformed_cached_state_becomes_error_row(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    monkeypatch.setattr(tracker, '_tracker_folder', lambda: tmp_path)
    monkeypatch.setattr(tracker.subprocess, 'Popen', lambda *a, **k: None)
    now = datetime(2026, 12, 10, tzinfo=timezone.utc)
    bad = ['arm', {'sha': 'a' * 64, 'N': 3205, 'min_days': 30}, {'state': 'collecting', 'counts': None}]
    tracker._write_cache(tmp_path, {'at': now.isoformat(), 'ok': True, 'entries': [bad]})
    rows = tracker._registered_cached_and_start(now=now)
    assert rows[0][2] == {'state': 'error', 'error': '快取進度格式唔啱'}


def test_null_state_and_unencodable_text_only_mark_their_rows(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    monkeypatch.setattr(tracker, '_tracker_folder', lambda: tmp_path)
    monkeypatch.setattr(tracker.subprocess, 'Popen', lambda *a, **k: None)
    now = datetime(2026, 12, 10, tzinfo=timezone.utc)
    arm = {'sha': 'a' * 64, 'N': 3205, 'min_days': 30}
    good = ['good', arm, {'state': 'collecting', 'counts': {'legs': 1, 'games': 1, 'days': 1}}]
    path = tmp_path / 'tracker-cache.json'
    import json
    path.write_text(json.dumps({'at': now.isoformat(), 'ok': True,
                                'entries': [good, ['nul', arm, None], ['bad', arm, {'error': '\ud800'}]]}))
    rows = {r[0]: r[2] for r in tracker._registered_cached_and_start(now=now)}
    assert rows['good']['state'] == 'collecting' and rows['nul']['state'] == 'error'
    rows['bad']['error'].encode('utf-8')


def test_bad_arm_metadata_isolated_and_child_output_ascii(tmp_path, monkeypatch):
    import json
    from datetime import datetime, timezone
    monkeypatch.setattr(tracker, '_tracker_folder', lambda: tmp_path)
    monkeypatch.setattr(tracker.subprocess, 'Popen', lambda *a, **k: None)
    now = datetime(2026, 12, 10, tzinfo=timezone.utc)
    good = ['good', {'sha': 'a' * 64, 'N': 3205, 'min_days': 30}, {'state': 'collecting', 'counts': {'legs': 1, 'games': 1, 'days': 1}}]
    bad = ['bad', {'sha': 'b' * 64, 'N': None, 'min_days': 30}, {'state': 'collecting'}]
    (tmp_path / 'tracker-cache.json').write_text(json.dumps({'at': now.isoformat(), 'ok': True, 'entries': [good, bad]}))
    rows = tracker._registered_cached_and_start(now=now)
    assert [r for r in rows if r[0] == 'good'][0][2]['state'] == 'collecting'
    assert any(r[0] == 'registry' and 'bad' in r[2]['error'] for r in rows)
    assert 'ensure_ascii=True' in tracker._REGISTERED_CHILD


def test_non_hex_sha_row_is_isolated(tmp_path, monkeypatch):
    import json
    from datetime import datetime, timezone
    monkeypatch.setattr(tracker, '_tracker_folder', lambda: tmp_path)
    monkeypatch.setattr(tracker.subprocess, 'Popen', lambda *a, **k: None)
    now = datetime(2026, 12, 10, tzinfo=timezone.utc)
    bad = ['bad', {'sha': '\ud800' + 'a' * 63, 'N': 1, 'min_days': 1}, {'state': 'collecting'}]
    (tmp_path / 'tracker-cache.json').write_text(json.dumps({'at': now.isoformat(), 'ok': True, 'entries': [bad]}))
    rows = tracker._registered_cached_and_start(now=now)
    assert all(r[0] == 'registry' for r in rows)


def test_frozen_verdict_survives_paused_or_errored_blind_status(monkeypatch):
    sha = 'a' * 64
    verdict = {'state': 'evaluated', 'evaluations': {'arm': {'verdict': 'PASS', 'reason': 'r'}}}
    for status in ({'arm_id': 'arm', 'manifest_sha256': sha, 'outcomes_visible': False, 'state': 'paused',
                    'counts': {'legs': 1, 'games': 1, 'days': 1}}, {'error': 'witness offline'}):
        monkeypatch.setattr(tracker, '_registered_child', lambda *a, s=status: {
            'arms': {'arm': {'sha': sha, 'N': 3205, 'min_days': 30}}, 'statuses': {'arm': s},
            'judgments': {'arm': verdict}})
        entries = tracker._registered_progress(lambda *a: None)
        assert entries[0][2]['judgment'] == verdict
        assert tracker._checked_state(dict(entries[0][2]))['judgment'] == verdict


def test_whole_scan_failure_keeps_only_dated_historical_verdict(tmp_path, monkeypatch):
    from datetime import datetime, timedelta, timezone
    first = datetime(2026, 12, 30, tzinfo=timezone.utc)
    entry = _arm_entry()
    judgment = {'state': 'evaluated', 'evaluations': {'arm': {'verdict': 'PASS'}}}
    entry[2]['judgment'] = judgment
    monkeypatch.setenv('WC_FORWARD_BOARD_ROOT', str(tmp_path))
    monkeypatch.setattr(tracker, '_tracker_folder', lambda: tmp_path)
    tracker._write_cache(tmp_path, {'at': first.isoformat(), 'ok': True, 'entries': [entry]})
    def timeout():
        raise TimeoutError('scan timeout')
    monkeypatch.setattr(tracker, '_registered_child', timeout)

    def board_row(entries):
        rows = []
        tracker._append_registered_rows(tracker._forward_board(), rows, entries)
        return rows[0]

    # The existing cache-age boundary is inclusive; one second later it is historical.
    boundary = first + timedelta(hours=tracker._CACHE_MAX_AGE_HOURS)
    assert board_row(tracker._registered_cached_and_start(now=boundary, start=False))['verdict'] == 'PASS'
    stale = board_row(tracker._registered_cached_and_start(now=boundary + timedelta(seconds=1), start=False))
    assert stale['status'] == 'error' and 'verdict' not in stale and first.isoformat() in stale['note']

    for hour in (37, 38):
        now = first + timedelta(hours=hour)
        tracker._scan_and_cache(tmp_path, lambda *_: None, now.isoformat())
        cache = tracker._read_cache(tmp_path)
        state = cache['entries'][0][2]
        assert cache['ok'] is False and 'judgment' not in state
        assert state['previous_judgment'] == {'at': first.isoformat(), 'judgment': judgment}
        tracker._refresh_registered_board(tmp_path)
        published = json.loads((tmp_path / 'nba.json').read_text())['tests'][0]
        assert published == board_row(tracker._registered_cached_and_start(now=now, start=False))
        assert published['status'] == 'error' and 'verdict' not in published
        assert all(text in published['note'] for text in ('scan timeout', first.isoformat(), '舊判決 PASS'))
    monkeypatch.setattr(tracker, '_registered_progress', lambda notify: [entry])
    tracker._scan_and_cache(tmp_path, lambda *_: None, (now + timedelta(hours=1)).isoformat())
    restored = board_row(tracker._read_cache(tmp_path)['entries'])
    assert restored['status'] == 'decided' and restored['verdict'] == 'PASS'

    replacement = _arm_entry()
    replacement[1]['sha'] = 'b' * 64
    monkeypatch.setattr(tracker, '_registered_progress', lambda notify: [replacement])
    tracker._scan_and_cache(tmp_path, lambda *_: None, (now + timedelta(hours=2)).isoformat())
    row = board_row(tracker._read_cache(tmp_path)['entries'])
    assert row['status'] == 'collecting' and 'verdict' not in row and 'PASS' not in row['note']


def test_old_failed_cache_has_no_known_verdict_time(tmp_path):
    entry = _arm_entry()
    entry[2] = {'state': 'error', 'error': 'timeout',
                'judgment': {'state': 'evaluated', 'evaluations': {'arm': {'verdict': 'PASS'}}}}
    for scan_ok in (False, True):  # whole scan failed, or only this arm disappeared
        tracker._write_cache(tmp_path, {'at': 'failed-scan-time', 'ok': scan_ok, 'entries': [entry]})
        state = tracker._read_cache(tmp_path)['entries'][0][2]
        assert 'judgment' not in state and state['previous_judgment']['at'] is None
        assert '時間不詳' in state['error'] and 'failed-scan-time' not in state['error']


def test_null_verdict_file_reports_error(tmp_path):
    import subprocess, sys, json
    code = tracker._REGISTERED_CHILD
    assert 'frozen verdict is not a verdict object' in code


def test_bad_progress_keeps_valid_verdict_and_bad_verdict_is_error():
    verdict = {'state': 'evaluated', 'evaluations': {'arm': {'verdict': 'PASS'}}}
    state = {'state': 'collecting', 'counts': {'legs': 1, 'games': 1, 'days': 1, 'excluded': [1]}, 'judgment': verdict}
    out = tracker._checked_state(state)
    assert out['state'] == 'error' and out['judgment'] == verdict
    bad = tracker._checked_state({'state': 'collecting', 'counts': {'legs': 1, 'games': 1, 'days': 1},
                                  'judgment': {'state': 'evaluated', 'evaluations': [1]}})
    assert bad['judgment']['state'] == 'error'


def test_one_bad_evaluation_keeps_other_arms_pass():
    j = tracker._checked_judgment({'state': 'evaluated', 'evaluations': {'a': {'verdict': 'PASS'}, 'b': [1]}})
    assert j['evaluations']['a']['verdict'] == 'PASS' and j['evaluations']['b']['verdict'] is None


def test_vanished_judged_arm_stays_visible(tmp_path, monkeypatch):
    verdict = {'state': 'evaluated', 'evaluations': {'arm': {'verdict': 'PASS'}}}
    meta = {'sha': 'a' * 64, 'N': 3205, 'min_days': 30}
    tracker._write_cache(tmp_path, {'at': 'T0', 'ok': True, 'entries': [
        ['arm', meta, {'state': 'collecting', 'counts': {'legs': 1, 'games': 1, 'days': 1}, 'judgment': verdict}]]})
    monkeypatch.setattr(tracker, '_registered_progress', lambda notify: [])
    tracker._scan_and_cache(tmp_path, lambda *a: None, 'T1')
    import json
    rows = json.loads((tmp_path / 'tracker-cache.json').read_text())['entries']
    assert rows[0][0] == 'arm' and rows[0][2]['previous_judgment'] == {'at': 'T0', 'judgment': verdict}


def test_failed_verdict_read_keeps_last_good_and_bad_text_isolated(tmp_path, monkeypatch):
    import json
    verdict = {'state': 'evaluated', 'evaluations': {'arm': {'verdict': 'PASS'}, 'other': {'reason': '\ud800'}}}
    meta = {'sha': 'a' * 64, 'N': 3205, 'min_days': 30}
    progress = {'state': 'collecting', 'counts': {'legs': 1, 'games': 1, 'days': 1}}
    tracker._write_cache(tmp_path, {'at': 'T0', 'ok': True, 'entries': [['arm', meta, {**progress, 'judgment': tracker._checked_judgment(verdict)}]]})
    monkeypatch.setattr(tracker, '_registered_progress',
                        lambda notify: [('arm', meta, {**progress, 'judgment': {'state': 'error', 'detail': 'unreadable'}})])
    tracker._scan_and_cache(tmp_path, lambda *a: None, 'T1')
    rows = json.loads((tmp_path / 'tracker-cache.json').read_text())['entries']
    assert rows[0][2]['previous_judgment']['judgment']['evaluations']['arm']['verdict'] == 'PASS'
    assert 'unreadable' in rows[0][2]['error'] and 'judgment' not in rows[0][2]


def test_evaluated_family_with_broken_arm_entry_keeps_old_pass(tmp_path, monkeypatch):
    import json
    meta = {'sha': 'a' * 64, 'N': 3205, 'min_days': 30}
    progress = {'state': 'collecting', 'counts': {'legs': 1, 'games': 1, 'days': 1}}
    old = {'state': 'evaluated', 'evaluations': {'arm': {'verdict': 'PASS'}}}
    tracker._write_cache(tmp_path, {'at': 'T0', 'ok': True, 'entries': [['arm', meta, {**progress, 'judgment': old}]]})
    for broken in ({'state': 'evaluated', 'evaluations': {'arm': []}}, {'state': 'evaluated', 'evaluations': {}}):
        monkeypatch.setattr(tracker, '_registered_progress', lambda notify, b=broken: [('arm', meta, {**progress, 'judgment': b})])
        tracker._scan_and_cache(tmp_path, lambda *a: None, 'T1')
        rows = json.loads((tmp_path / 'tracker-cache.json').read_text())['entries']
        assert rows[0][2]['previous_judgment'] == {'at': 'T0', 'judgment': old}
        assert rows[0][2]['state'] == 'error' and 'judgment' not in rows[0][2]


def test_pending_or_odd_verdict_never_replaces_cached_pass(tmp_path, monkeypatch):
    import json
    meta = {'sha': 'a' * 64, 'N': 3205, 'min_days': 30}
    progress = {'state': 'collecting', 'counts': {'legs': 1, 'games': 1, 'days': 1}}
    old = {'state': 'evaluated', 'evaluations': {'arm': {'verdict': 'PASS'}}}
    tracker._write_cache(tmp_path, {'at': 'T0', 'ok': True, 'entries': [['arm', meta, {**progress, 'judgment': old}]]})
    for new in ({'state': 'pending', 'reason': 'data_unavailable'}, {'state': 'evaluated', 'evaluations': {'arm': {'verdict': True}}}):
        monkeypatch.setattr(tracker, '_registered_progress', lambda notify, n=new: [('arm', meta, {**progress, 'judgment': n})])
        tracker._scan_and_cache(tmp_path, lambda *a: None, 'T1')
        rows = json.loads((tmp_path / 'tracker-cache.json').read_text())['entries']
        assert rows[0][2]['previous_judgment'] == {'at': 'T0', 'judgment': old}
        assert rows[0][2]['state'] == 'error' and 'judgment' not in rows[0][2]


def test_background_refresh_replaces_initial_error_and_preserves_other_rows(tmp_path, monkeypatch):
    fb = tracker._forward_board()
    monkeypatch.setenv('WC_FORWARD_BOARD_ROOT', str(tmp_path))
    fb.publish('nba', [fb.row('ordinary', 'ordinary', 'exp'),
                       fb.row('learn_registry_000', 'registry', 'registry', status='error')])
    before = json.loads((tmp_path / 'nba.json').read_text())['updated_at']
    tracker._write_cache(tmp_path, {'at': '2026-12-11T08:14:55+00:00', 'ok': True, 'entries': []})
    tracker._refresh_registered_board(tmp_path)
    board = json.loads((tmp_path / 'nba.json').read_text())
    assert [r['key'] for r in board['tests']] == ['ordinary']
    assert board['updated_at'] == before


def test_corrupt_board_recovers_in_foreground_and_background(tmp_path, monkeypatch):
    monkeypatch.setenv('WC_FORWARD_BOARD_ROOT', str(tmp_path))
    fb = tracker._forward_board()
    path = tmp_path / 'nba.json'
    path.write_text('{broken foreground')
    fb.publish('nba', [fb.row('ordinary', 'ordinary', 'exp')], preserve_prefix='learn_')
    assert json.loads(path.read_text())['tests'][0]['key'] == 'ordinary'
    path.write_text('{broken background')
    tracker._write_cache(tmp_path, {'at': '2026-12-11T08:14:55+00:00', 'ok': True,
                                   'entries': [['registry', tracker._REGISTRY_ROW, {'error': 'fresh'}]]})
    tracker._refresh_registered_board(tmp_path)
    assert 'fresh' in json.loads(path.read_text())['tests'][0]['note']
    assert {p.read_text() for p in tmp_path.glob('nba.json.corrupt-*')} == {
        '{broken foreground', '{broken background'}


def test_check_reports_background_start_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(tracker, 'FORWARD_TESTS', ())
    monkeypatch.setattr(tracker, '_tracker_folder', lambda: tmp_path)
    monkeypatch.setenv('WC_FORWARD_BOARD_ROOT', str(tmp_path))
    monkeypatch.setattr(tracker.subprocess, 'Popen', lambda *a, **k: (_ for _ in ()).throw(OSError('spawn denied')))
    report = tracker.check(ledger=tmp_path, analysis=tmp_path, reports=tmp_path, notify=lambda *a: None, tests=tracker.FORWARD_TESTS)
    assert any('spawn denied' in str(item.get('error', '')) for item in report.values())
    board = json.loads((tmp_path / 'nba.json').read_text())
    assert any('spawn denied' in row['note'] for row in board['tests'])
    assert 'spawn denied' in tracker.summary_line(report)
    import nba_daily_schedule as schedule
    from types import SimpleNamespace
    steps = []
    monkeypatch.setattr(schedule.market_ledger, 'ledger_root', lambda: tmp_path)
    monkeypatch.setattr(schedule, 'forward_tracker', tracker)
    original_check = tracker.check
    monkeypatch.setattr(tracker, 'check', lambda **kwargs: original_check(**kwargs, tests=tracker.FORWARD_TESTS))
    schedule._forward_tracker(SimpleNamespace(step=lambda *args, **kwargs: steps.append((args, kwargs))))
    assert 'spawn denied' in steps[0][1]['summary']


def test_foreground_keeps_newer_background_rows(tmp_path, monkeypatch):
    monkeypatch.setattr(tracker, 'FORWARD_TESTS', ())
    monkeypatch.setattr(tracker, '_tracker_folder', lambda: tmp_path)
    monkeypatch.setenv('WC_FORWARD_BOARD_ROOT', str(tmp_path))
    old = {'at': '2026-12-11T08:00:00+00:00', 'ok': True,
           'entries': [['registry', tracker._REGISTRY_ROW, {'error': 'old'}]]}
    new = {'at': '2026-12-11T09:00:00+00:00', 'ok': True,
           'entries': [['registry', tracker._REGISTRY_ROW, {'error': 'new'}]]}
    tracker._write_cache(tmp_path, old)
    monkeypatch.setattr(tracker.subprocess, 'Popen', lambda *a, **k: None)
    original = tracker._append_registered_rows
    refreshed = []
    def refresh_between_read_and_publish(board, rows, entries):
        original(board, rows, entries)
        if not refreshed:
            refreshed.append(True)
            tracker._write_cache(tmp_path, new)
            tracker._refresh_registered_board(tmp_path)
    monkeypatch.setattr(tracker, '_append_registered_rows', refresh_between_read_and_publish)
    tracker.check(ledger=tmp_path, analysis=tmp_path, reports=tmp_path, notify=lambda *a: None, tests=tracker.FORWARD_TESTS)
    board = json.loads((tmp_path / 'nba.json').read_text())
    assert any('new' in row['note'] for row in board['tests'])
    assert not any('old' in row['note'] for row in board['tests'])


def test_background_worker_keeps_newer_scheduler_board(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    from types import SimpleNamespace
    fb = tracker._forward_board()
    monkeypatch.setenv('WC_FORWARD_BOARD_ROOT', str(tmp_path))
    monkeypatch.delenv('PYTEST_CURRENT_TEST', raising=False)
    monkeypatch.setattr(tracker, '_tracker_folder', lambda: tmp_path)
    monkeypatch.setitem(sys.modules, 'nba_daily_schedule', SimpleNamespace(notify_once=lambda *a, **k: None))
    old = datetime(2026, 1, 1, tzinfo=timezone.utc)
    new = datetime(2026, 1, 2, tzinfo=timezone.utc)
    fb.publish('nba', [fb.row('ordinary', 'old', 'exp')], now=old)
    monkeypatch.setattr(tracker, '_scan_and_cache', lambda *a: tracker._write_cache(tmp_path, {'at': 'x', 'ok': True, 'entries': []}))
    original = tracker._read_cache
    def concurrent_write(folder):
        fb.publish('nba', [fb.row('ordinary', 'new', 'exp')], now=new)
        return original(folder)
    monkeypatch.setattr(tracker, '_read_cache', concurrent_write)
    tracker._registered_background()
    board = json.loads((tmp_path / 'nba.json').read_text())
    assert board['updated_at'] == new.isoformat()
    assert board['tests'][0]['label'] == 'new'


def test_residual_checkpoint_does_not_require_a_bet_count():
    # FG3 collided with the featured F* prefix and crashed the whole job's summary.
    report = {t.key: {"error": "unavailable"} for t in tracker.FORWARD_TESTS}
    for key in ("ast_residual", "fg3_residual"):
        report[key] = {"days": 18, "flagged_legs": 1004,
                       "checkpoint": {"days": 30, "flagged_legs": 3000}, "ready": False}
    report["featured_250"] = {"bets": 187, "checkpoint": {"bets": 250}, "ready": False}
    line = tracker.summary_line(report)
    assert line.count("18/30 日、1004/3000 腿") == 2
    assert "187/250 注" in line


def test_shared_script_status_only_read_once_per_pass(tmp_path, monkeypatch):
    arms = tuple(t for t in tracker.FORWARD_TESTS if t.test in ("FG3", "AST"))
    calls = []

    class Evaluation:
        @staticmethod
        def status(ledger, analysis):
            calls.append(ledger)
            return {t.test: {"checkpoint": {"days": 30, "flagged_legs": 3000},
                             "days": 18, "flagged_legs": 10, "ready": False} for t in arms}

    class Board:
        @staticmethod
        def row(*args, **kwargs):
            return kwargs

        @staticmethod
        def publish(*args):
            pass

    monkeypatch.setattr(tracker, "_forward_board", lambda: Board)
    for _ in range(2):
        report = tracker.check(ledger=tmp_path, analysis=tmp_path, reports=tmp_path, tests=arms,
                               notify=lambda *args: None, loader=lambda _: Evaluation)
        assert all(report[t.key]["days"] == 18 for t in arms)
    assert calls == [tmp_path, tmp_path]


def test_v2_rollback_summary_uses_bet_checkpoint():
    line = tracker.summary_line({'featured_v2_rollback': {'bets': 12, 'checkpoint': {'bets': 150}, 'ready': False}})
    assert '12/150 注' in line


def test_ou_sgm_numbers_read_baseline_reference():
    """EXP-20261221-08/09：大細 SGM 對照只係參考，訊息要讀 baseline_reference。"""
    t = next(x for x in tracker.FORWARD_TESTS if x.test == "OU_SGM_BUFFER")
    base = {"progress": {"bets": 100}, "roi": 0.1, "ci95": [-0.1, 0.3]}
    with_ref = tracker._numbers(t, {**base, "baseline_reference": {
        "label": "參考・唔凍結", "baseline_bets": 1, "baseline_roi": 0.5,
        "roi_difference": -0.4, "difference_ci95": [-0.6, -0.2]}})
    assert "參考・唔凍結：同期 1 張" in with_ref and "+50.0pp" in with_ref and "None" not in with_ref
    without = tracker._numbers(t, {**base, "baseline_reference": None})
    assert without.endswith("同期參考暫缺") and "None" not in without


def test_enough_bets_but_not_days_explains_wait():
    fb, t = tracker._forward_board(), next(t for t in tracker.FORWARD_TESTS if t.key == "sgm_return")
    item = {"bets": 119, "days": 21, "checkpoint": {"days": 30, "bets": 100}, "ready": False}
    row = tracker._board_row(fb, t, item)
    assert "21/30" in row["note"] or row["unit"] == "日"
    assert "仲要等賽日" not in tracker._board_row(fb, t, {**item, "days": 30, "ready": True})["note"]


def test_stopped_3pm_bb_reads_its_own_frozen_result(tmp_path):
    test = next(t for t in tracker.FORWARD_TESTS if t.key == "3pm_bb")
    assert test.stopped
    (tmp_path / "EXP-20261212-02-3PM_BB-result.json").write_text(json.dumps(
        {"experiment": "EXP-20261212-02", "test": "3PM_BB", "progress": {"bets": 2036, "days": 7, "checkpoint": {"bets": 2000}, "ready": True}, "verdict": "REJECT"}))
    report = tracker.check(ledger=tmp_path, analysis=tmp_path, reports=tmp_path, tests=(test,),
                           loader=lambda _: (_ for _ in ()).throw(AssertionError("loaded")),
                           notify=lambda *a: (_ for _ in ()).throw(AssertionError("notified")))
    row = tracker._board_row(tracker._forward_board(), test, report[test.key])
    assert (row["status"], row["count"], row["minimum"], row["unit"]) == ("stop", 2036, 2000, "腿")
    assert row["note"] == "REJECT，Kelvin 2026-12-26"
    assert "EXP-20261212-02 已停（REJECT，Kelvin 2026-12-26）" in tracker.summary_line(report)


def test_invalid_stopped_evidence_is_isolated(tmp_path):
    stopped = next(t for t in tracker.FORWARD_TESTS if t.key == "3pm_bb")
    active = tracker.ForwardTest("later", "later", "exp", "fake", "X", "none")
    class Script:
        def status(self, *args):
            return {"X": {"ready": False, "checkpoint": {"bets": 10}}}
    valid = {"experiment": "EXP-20261212-02", "test": "3PM_BB", "verdict": "REJECT",
             "progress": {"bets": 2036, "checkpoint": {"bets": 2000}, "ready": True}}
    bad = [[], {**valid, "progress": None}, {**valid, "progress": {"checkpoint": None}},
           {**valid, "experiment": "other"}, {**valid, "test": "other"}, {**valid, "verdict": "PASS"},
           {**valid, "progress": {"bets": 1999, "checkpoint": {"bets": 2000}, "ready": True}},
           {**valid, "progress": {"bets": 2036, "checkpoint": {"bets": 1}, "ready": True}}]
    for data in bad:
        (tmp_path / "EXP-20261212-02-3PM_BB-result.json").write_text(json.dumps(data))
        receipt = {}
        report = tracker.check(ledger=tmp_path, analysis=tmp_path, reports=tmp_path,
                               tests=(stopped, active), loader=lambda _: Script(),
                               notify=lambda *args: None, receipt=receipt)
        assert report[stopped.key].get("frozen_error")
        assert report[active.key]["ready"] is False
        assert receipt["stopped_verified"] == 0 and receipt["stopped_unverified"] == 1
        row = tracker._board_row(tracker._forward_board(), stopped, report[stopped.key])
        assert row["status"] == "stop" and row["count"] is None and "讀取失敗" in row["note"]


def test_segmented_versions_judge_and_notify_separately(tmp_path, monkeypatch):
    """EXP-20261202-06：每個模型版本自己夠數、自己凍結、自己通知；舊嘅唔分版本凍結檔照讀唔重判。"""
    test = next(t for t in tracker.FORWARD_TESTS if t.test == 'MP')
    fb, published, sent, judged = tracker._forward_board(), [], [], []
    class Board:
        row = staticmethod(fb.row)
        def publish(self, domain, rows, **kwargs): published[:] = rows
    monkeypatch.setattr(tracker, '_forward_board', lambda: Board())
    cp = {'days': 28, 'bets': 600}
    old, new = 'nba_engine:ms2:a', 'nba_engine:ms2m3:c'
    versions = {old: {'days': 28, 'bets': 610, 'checkpoint': cp, 'ready': True, 'probability_model_id': old},
                new: {'days': 3, 'bets': 40, 'checkpoint': cp, 'ready': False, 'probability_model_id': new}}
    class Script:
        def status(self, *args):
            return {'MP': {**versions[new], 'versions': versions, 'anomalies': [{'day': 'x'}]}}
        def evaluate(self, ledger, analysis, reports, only=None, version=None):
            judged.append(version)
            return {'MP': {'test': 'MP', 'verdict': 'worse', 'n_bets': 610, 'days': 28, 'probability_model_id': version,
                           'primary_delta': -0.05, 'ci95': [-0.1, -0.01]}}
    run = lambda: tracker.check(ledger=tmp_path, analysis=tmp_path, reports=tmp_path, tests=(test,), loader=lambda _: Script(),
                                notify=lambda k, m: sent.append((k, m)))
    run()
    assert judged == [old] and [k for k, _ in sent] == [f'forward-ready:ms2_profit:{old}'] and '模型 ms2' in sent[0][1]
    assert [(r['key'], r['status'], r['count']) for r in published] == [
        ('ms2_profit', 'collecting', 3), (f'ms2_profit@{old}', 'decided', 28)]
    assert 'ms2 610 注／28 日' in published[0]['note'] and '1 項模型版本異常' in published[0]['note']
    # 舊嘅唔分版本凍結檔：自己一行「舊格式，未能重驗」；唔改檔、唔佔現役版本主列、唔發判決
    path = tmp_path / 'EXP-20261127-41-MP-result.json'
    path.write_text(json.dumps({'test': 'MP', 'verdict': 'no_difference', 'n_bets': 600, 'days': 30}))
    before = path.read_bytes()
    sent.clear()
    run()
    rows = {r['key']: r for r in published}
    assert rows['ms2_profit']['status'] == 'collecting' and rows['ms2_profit']['count'] == 3
    legacy = rows[f'ms2_profit@{path.name}']
    assert legacy['status'] == 'error' and '舊格式，未能重驗' in legacy['note'] and not legacy.get('verdict')
    assert 'forward-ready:ms2_profit' not in [k for k, _ in sent] and path.read_bytes() == before


def test_past_missing_day_shows_as_blocked(monkeypatch):
    test = next(t for t in tracker.FORWARD_TESTS if t.test == 'FEATURED_V2_ROLLBACK')
    base = {'bets': 8, 'days': 3, 'checkpoint': {'bets': 150}, 'ready': False}
    class Script:
        def status(self, *args): return {test.test: {**base, 'missing': missing}}
    published = []
    fb = tracker._forward_board()
    class Board:
        row = staticmethod(fb.row)
        def publish(self, domain, rows, **kwargs): published[:] = rows
    monkeypatch.setattr(tracker, '_forward_board', lambda: Board())
    run = lambda: tracker.check(ledger=Path('/x'), analysis=Path('/x'), reports=Path('/x'), tests=(test,), loader=lambda _: Script(), notify=None)
    missing = {'date': '2026-12-20', 'reason': 'missing_decision_or_result', 'has_decision': False, 'has_result': False}
    report = run()
    assert published[0]['status'] == 'stalled' and '2026-12-20（冇賽前決定檔' in published[0]['note']
    assert '阻塞：2026-12-20' in tracker.summary_line(report)
    missing = {**missing, 'date': '2099-01-01'}   # 今日／之後未齊係正常等賽果
    run()
    assert published[0]['status'] == 'collecting'


def test_frozen_file_names_match_the_scripts():
    for test in tracker.FORWARD_TESTS:
        source = (REPO / test.script).read_text(encoding='utf-8')
        assert test.experiment.split()[0] in source and '-result.json' in source, test.key


def test_annotate_lists_skipped_days():
    row = tracker._annotate({'status': 'collecting'}, {'skipped_days': ['2026-12-26', '2026-12-28']})
    assert row == {'status': 'collecting', 'note': '賽前資料唔齊，冇計 2 日：2026-12-26、2026-12-28'}
    assert 'note' not in tracker._annotate({'status': 'collecting'}, {'skipped_days': []})
    assert 'note' not in tracker._annotate({'status': 'collecting'}, {'skipped_days': ['2999-01-01']})   # 未到嘅賽日唔算缺


def test_v2_skipped_days_stay_on_board_after_freezing(tmp_path, monkeypatch):
    """首次凍結同之後每次重讀，總板都要仲列住缺日（D41）。"""
    from test_nba_featured_v2_forward import forward, write_day
    monkeypatch.setattr(forward, '_rest_day', lambda *args: False)
    write_day(tmp_path, '2026-12-22', 75)
    write_day(tmp_path, '2026-12-24', 75)
    test = next(t for t in tracker.FORWARD_TESTS if t.test == 'FEATURED_V2_ROLLBACK')
    published = []
    fb = tracker._forward_board()
    class Board:
        row = staticmethod(fb.row)
        def publish(self, domain, rows, **kwargs): published[:] = rows
    monkeypatch.setattr(tracker, '_forward_board', lambda: Board())
    for _ in range(2):
        published.clear()
        report = tracker.check(ledger=tmp_path, analysis=tmp_path, reports=tmp_path, tests=(test,), loader=lambda _: forward, notify=lambda *a, **k: None)
        assert report[test.key]['frozen_state'] and report[test.key]['bets'] == 150
        assert '冇計 1 日：2026-12-23' in published[0]['note']
