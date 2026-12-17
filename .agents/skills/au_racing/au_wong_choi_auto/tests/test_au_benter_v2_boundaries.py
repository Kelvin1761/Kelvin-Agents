import json
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import au_benter_stage2 as b


SYD = ZoneInfo('Australia/Sydney')


def test_utc_z_and_offset_are_equivalent():
    start = datetime.fromisoformat('2026-12-18T14:00:00+11:00')
    def select(timestamp):
        evidence = {'document': {'snapshots': [{'captured_at': timestamp, 'races': {}}]}}
        return b.select_sb_quote(evidence, race_start=start, meeting_day='2026-12-18')
    assert select('2026-12-17T23:25:00Z')['captured_at'] == select('2026-12-17T23:25:00+00:00')['captured_at']


def test_scoring_snapshot_before_quote(tmp_path):
    meeting = tmp_path / '2026-12-18 Venue Race 1-1'
    for label, time in [('early', '08:21'), ('late', '11:10')]:
        snap = meeting / '_prediction_snapshots' / label
        snap.mkdir(parents=True)
        (snap / 'manifest.json').write_text(json.dumps({'created_at': f'2026-12-18T{time}:00+11:00'}))
        (snap / 'Race_1_Auto_Scoring.csv').write_text('test')
    core = SimpleNamespace(load_prediction_rows=lambda path, platform: {1: path.name})
    selected = b.select_sb_scoring_snapshot(core, meeting, datetime(2026, 12, 18, 10, 25, tzinfo=SYD),
                                            datetime(2026, 12, 18, 11, 30, tzinfo=SYD))
    assert selected[0].name == 'early'


@pytest.mark.parametrize('count', [19, 20, 21, 59, 60])
def test_coefficient_warmup_boundary(count):
    from datetime import date, timedelta
    days = [(date(2026, 1, 1) + timedelta(days=i)).isoformat() for i in range(count - 1)]
    result = b.coefficients([], days, '2027-01-01')
    assert result['version'] == ('warmup' if count <= 20 else 'insufficient_fit')
