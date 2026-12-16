import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / '.agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts'))
from hkjc_racing_engine.career import classify_career, classify_finish_status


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
