import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / '.agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts'))
from hkjc_racing_engine.career import classify_career, classify_finish_status
from hkjc_racing_engine.starts import is_valid_start
from hkjc_racing_engine.past_runs import is_actual_start


def test_replay_predicate_matches_sampled_dev_codes():
    # All distinct pos values observed in horses_dev.jsonl.gz (2026-12-16 dev bundle).
    codes = [*(f'{n:02}' for n in range(1, 15)), '17', 'WV', 'WV-A',
             'PU', 'WX', 'WX-A', 'UR', 'DNF', 'TNP', 'FE', 'WXNR', 'DISQ']
    codes += ['', None, '  w-other ', 'VOID', 'SCR', '退出', 'unknown', 0, 1]
    for raw in codes:
        old = str(raw or '').strip().upper()
        expected = bool(old) and not old.startswith('W') and old != 'VOID'
        assert is_valid_start(raw) == expected
        assert is_actual_start({'placing_raw': raw}) == expected


def test_withdrawn_and_started_without_finish():
    for code in ('WV', 'WV-A', 'WX', 'WX-A', 'SCR'):
        assert classify_finish_status(0, code) == 'withdrawn'
        assert classify_finish_status(1, code) == 'withdrawn'
    for code in ('PU', 'UR', 'DNF'):
        assert classify_finish_status(0, code) == 'started_no_finish'
    assert classify_finish_status(2) == 'finished'
    assert classify_finish_status(0) == 'unknown'


def test_shared_career_classification():
    assert classify_career(0, debut=True) == 'DEBUT'
    assert classify_career(0, debut=True, imported=True) == 'IMPORTED_DEBUT'
    assert classify_career(0, debut=True, unverified=True) == 'HISTORY_UNVERIFIED'
    assert classify_career(5) == 'EARLY_CAREER'
    assert classify_career(6) == 'ESTABLISHED'
