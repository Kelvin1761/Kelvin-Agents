import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / '.agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts'))
from hkjc_racing_engine.career import classify_career, classify_finish_status
from hkjc_racing_engine.starts import is_valid_start
from hkjc_racing_engine.past_runs import is_actual_start


def test_replay_predicate_matches_sampled_dev_codes():
    # Opus 12-16：中文退出標記，replay 計作出賽屬缺陷；dev 出現 0 次。
    replay_exceptions = {'退出'}
    # All distinct pos values observed in horses_dev.jsonl.gz (2026-12-16 dev bundle).
    codes = [*(f'{n:02}' for n in range(1, 15)), '17', 'WV', 'WV-A',
             'PU', 'WX', 'WX-A', 'UR', 'DNF', 'TNP', 'FE', 'WXNR', 'DISQ']
    codes += ['', None, '  w-other ', 'VOID', 'SCR', '退出', 'unknown', 0, 1]
    for raw in codes:
        old = str(raw or '').strip().upper()
        expected = bool(old) and not old.startswith('W') and old != 'VOID'
        if old in replay_exceptions:
            assert expected
            expected = False
        assert is_valid_start(raw) == expected
        assert is_actual_start({'placing_raw': raw}) == expected


def test_withdrawn_and_started_without_finish():
    assert not is_valid_start('退出')
    for code in ('WV', 'WV-A', 'WX', 'WX-A', 'SCR'):
        assert classify_finish_status(0, code) == 'withdrawn'
        assert classify_finish_status(1, code) == 'withdrawn'
    for code in ('PU', 'UR', 'DNF'):
        assert classify_finish_status(0, code) == 'started_no_finish'
        assert is_valid_start(code)
    assert classify_finish_status(2) == 'finished'
    assert classify_finish_status(0) == 'unknown'


def test_shared_career_classification():
    assert classify_career(0, debut=True) == 'DEBUT'
    assert classify_career(0, debut=True, imported=True) == 'IMPORTED_DEBUT'
    assert classify_career(0, debut=True, unverified=True) == 'HISTORY_UNVERIFIED'
    assert classify_career(5) == 'EARLY_CAREER'
    assert classify_career(6) == 'ESTABLISHED'


def test_legacy_preserves_original_past_runs_filter(monkeypatch):
    monkeypatch.setenv('WC_HKJC_LEGACY_SCRATCH_COUNT', '1')
    for raw in ('WV', 'WV-A', 'WX', 'W', '退出', '', None, 'VOID', 'PU'):
        code = str(raw or '').strip().upper()
        assert is_actual_start({'placing_raw': raw}) == (not (code.startswith(('WV', 'WX')) or code in {'W', '退出'}))
    assert not is_valid_start('WV')


def test_legacy_past_runs_matches_origin_main_fixture(monkeypatch):
    import ast
    import subprocess
    import types
    import hkjc_racing_engine.past_runs as current
    path = '.agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts/hkjc_racing_engine/past_runs.py'
    source = subprocess.check_output(['git', 'show', 'origin/main:' + path], cwd=ROOT, text=True)
    tree = ast.parse(source)
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'is_actual_start')
    namespace = {}
    exec(compile(ast.Module(body=[node], type_ignores=[]), path, 'exec'), namespace)
    monkeypatch.setenv('WC_HKJC_LEGACY_SCRATCH_COUNT', '1')
    fixture = [{'placing_raw': raw} for raw in ('WV', 'WV-A', 'WX', 'W', '退出', '', None, 'VOID', 'PU', '1')]
    assert [current.is_actual_start(row) for row in fixture] == [namespace['is_actual_start'](row) for row in fixture]
