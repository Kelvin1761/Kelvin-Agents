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
    ([30], 'no_unique_early_quote'),
])
def test_timing_only(minutes, expected):
    score = datetime.fromisoformat('2026-12-18T10:00:00+11:00')
    pool = {Path('score'): (score, {1: [{}]})}
    evidence = None if minutes is None else {'document': {'snapshots': [
        {'captured_at': (score + timedelta(minutes=m)).isoformat()} for m in minutes]}}
    start = score + timedelta(hours=3)
    args = (pool, pool, start, 1)
    assert audit.timing(*args, start, evidence, '2026-12-18') == expected
    assert audit.timing(*args, None, evidence, '2026-12-18') == 'missing_start'
    assert audit.timing(*args, score, evidence, '2026-12-18') == 'no_prerace_score'
