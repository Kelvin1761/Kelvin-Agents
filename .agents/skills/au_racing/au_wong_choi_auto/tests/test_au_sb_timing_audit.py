from datetime import datetime, timedelta
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import au_sb_timing_audit as audit


@pytest.mark.parametrize('minutes,expected', [
    (None, 'missing_odds_file'),
    ([], 'no_unique_early_quote'),
    ([-1], 'score_after_quote'),
    ([0], 'timing_match_only'),
    ([1, 1], 'no_unique_early_quote'),
    ([30], 'no_eligible_early_quote'),
])
def test_timing_only(minutes, expected):
    score = datetime.fromisoformat('2026-12-18T10:00:00+11:00')
    pool = {Path('score'): (score, {1: [{}]})}
    evidence = None if minutes is None else {'document': {'date': '2026-12-18', 'venue': 'Venue', 'snapshots': [
        {'captured_at': (score + timedelta(minutes=m)).isoformat()} for m in minutes]}}
    start = score + timedelta(hours=3)
    args = (pool, pool, start, 1)
    assert audit.timing(*args, start, evidence, '2026-12-18', 'Venue') == expected
    assert audit.timing(*args, None, evidence, '2026-12-18', 'Venue') == 'missing_start'
    assert audit.timing(*args, score, evidence, '2026-12-18', 'Venue') == 'no_prerace_score'


def test_bad_clock_cannot_prove_that_an_early_quote_was_absent():
    score = datetime.fromisoformat('2026-12-18T10:00:00+11:00')
    pool = {Path('score'): (score, {1: [{}]})}
    evidence = {'document': {'date': '2026-12-18', 'venue': 'Venue', 'snapshots': [{'captured_at': '2026-12-18T09:15:00'},
                                           {'captured_at': '2026-12-17T23:59:00+11:00'}]}}
    start = score + timedelta(hours=3)
    assert audit.timing(pool, pool, start, 1, start, evidence, '2026-12-18', 'Venue') == 'no_unique_early_quote'
    # An unreadable clock could also be a later eligible quote, after scoring.
    evidence['document']['snapshots'].append({'captured_at': '2026-12-18T09:30:00+11:00'})
    assert audit.timing(pool, pool, start, 1, start, evidence, '2026-12-18', 'Venue') == 'no_unique_early_quote'
