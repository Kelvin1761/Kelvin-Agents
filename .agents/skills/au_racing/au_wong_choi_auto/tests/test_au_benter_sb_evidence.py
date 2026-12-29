import json
from datetime import datetime
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import au_benter_stage2 as b


DAY = '2026-12-16'


def dt(value):
    return datetime.fromisoformat(value)


def snapshot(value, races=None):
    return {'captured_at': value, 'races': races if races is not None else {'1': {'1': {'Sportsbet-FixedWin': 2}}}}


def select(snaps, start='2026-12-16T11:00:00+11:00', now=None):
    evidence = {'document': {'snapshots': snaps}}
    return b.select_sb_quote(evidence, race_start=dt(start) if start else None, meeting_day=DAY,
                             now=dt(now) if now else None)


def test_time_boundaries_and_preview_now():
    snaps = [snapshot(f'2026-12-16T{t}+11:00') for t in ('10:25:00', '10:28:00', '10:30:00')]
    assert select(snaps)['captured_at'] == dt('2026-12-16T10:28:00+11:00')
    assert select(snaps, start='2026-12-16T10:35:00+11:00')['captured_at'] == dt('2026-12-16T10:25:00+11:00')
    assert select(snaps, now='2026-12-16T10:26:00+11:00')['captured_at'] == dt('2026-12-16T10:25:00+11:00')


def test_previous_day_duplicate_and_missing_start_rejected():
    yesterday = snapshot('2026-12-15T23:00:00+11:00')
    current = snapshot('2026-12-16T10:00:00+11:00')
    assert select([yesterday]) is None
    assert select([snapshot('2026-12-16T10:00:00')]) is None
    assert select([current, dict(current)]) is None
    assert select([current], start=None) is None
    cat = {'type': 'WIN', 'name': 'R1', 'venue': 'Venue', 'start': '2026-12-16T11:00:00+11:00'}
    assert b.sb_race_start([], DAY, 'Venue', 1) is None
    assert b.sb_race_start([cat, dict(cat)], DAY, 'Venue', 1) is None
    assert b.sb_race_start([cat], DAY, 'Venue', 1) == dt(cat['start'])


@pytest.mark.parametrize('arm,market', [('sb_early', 'Sportsbet-FixedWin'), ('sb_place_early', 'Sportsbet-FixedPlace')])
def test_latest_missing_race_or_price_does_not_fall_back(tmp_path, arm, market):
    rows = [{'horse_no': i, 'horse_name': str(i), 'ability_score': i} for i in range(1, 6)]
    runners = {str(i): {market: 2.5} for i in range(1, 6)}
    old = snapshot('2026-12-16T10:00:00+11:00', {'1': runners})
    for latest in (snapshot('2026-12-16T10:10:00+11:00', {}),
                   snapshot('2026-12-16T10:10:00+11:00', {'1': {k: v for k, v in runners.items() if k != '1'}})):
        path = tmp_path / 'Odds.json'
        path.write_text(json.dumps({'snapshots': [old, latest]}))
        race = {'rows': rows, 'number': 1, 'created': dt('2026-12-16T09:00:00+11:00'),
                'sb_evidence': b.load_sb_evidence(path), 'race_start': dt('2026-12-16T11:00:00+11:00')}
        assert b.compute_stage2(arm, {'day': DAY}, race, None)['pi'] is None

@pytest.mark.parametrize('arm', ['sb_early', 'sb_place_early'])
def test_unpriced_sixth_declared_runner_does_not_change_stage2(arm):
    day = '2026-12-19'
    rows = [{'horse_no': i, 'horse_name': str(i), 'ability_score': i} for i in range(1, 6)]
    runners = {str(i): {'Sportsbet-FixedWin': 4., 'Sportsbet-FixedPlace': 2.2} for i in range(1, 6)}
    snap = {'captured_at': day + 'T10:00:00+11:00', 'races': {'1': runners}}
    race = {'rows': rows, 'number': 1, 'venue': 'Venue', 'created': dt(day + 'T09:00:00+11:00'),
            'race_start': dt(day + 'T11:00:00+11:00'),
            'sb_evidence': {'path': 'Odds.json', 'sha256': 'abc', 'bytes': 1,
                        'document': {'date': day, 'venue': 'Venue', 'snapshots': [snap]}}}
    meeting = {'day': day, 'prior': [], 'predictions': [], 'results': [], 'params': {}}
    baseline = b.compute_stage2(arm, meeting, race, None)
    snap['field'] = {'1': {'runners': [1, 2, 3, 4, 5, 6], 'scratched': []}}
    result = b.compute_stage2(arm, meeting, race, None)
    assert baseline['pi'] is not None
    assert result['pi'] == baseline['pi']
    assert result['p'] == baseline['p']
    assert result['source'].get('skip_reason') != 'runner_mismatch'


def test_quote_hash_preserves_legacy_snapshot_when_field_added():
    import hashlib
    import json
    from datetime import datetime
    legacy = {'captured_at': '2026-12-18T10:00:00+11:00', 'races': {'1': {}}}
    expected = hashlib.sha256(json.dumps(legacy, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()
    snapshot = {**legacy, 'field': {'1': {'runners': [1], 'scratched': []}}}
    quote = b.select_sb_quote({'document': {'snapshots': [snapshot]}},
                              race_start=datetime.fromisoformat('2026-12-18T12:00:00+11:00'),
                              meeting_day='2026-12-18')
    assert quote['sb_snapshot_sha256'] == expected
    assert quote['field'] == snapshot['field']


@pytest.mark.parametrize('arm', ['sb_early', 'sb_place_early'])
def test_only_confirmed_late_scratches_explain_a_closed_field_gap(arm):
    day = '2026-12-24'
    rows = [dict(horse_no=i, horse_name=str(i), ability_score=i) for i in range(1, 7)]
    prices = {str(i): {'Sportsbet-FixedWin': 5., 'Sportsbet-FixedPlace': 2.} for i in range(1, 6)}
    snap = dict(captured_at=day + 'T10:04:20+11:00', races={'1': prices})
    evidence = dict(path='Odds.json', sha256='abc', bytes=1, document=dict(date=day, venue='Wagga', snapshots=[snap]))
    race = dict(rows=rows, number=1, venue='Wagga', created=dt(day + 'T00:41:25+11:00'),
                race_start=dt(day + 'T13:00:00+11:00'), sb_evidence=evidence)
    for field, expected in [
        (None, 'runner_mismatch'),
        ({'runners': list(range(1, 7)), 'scratched': []}, 'runner_mismatch'),
        ({'runners': list(range(1, 7)), 'scratched': [5, 6]}, 'runner_mismatch'),
        ({'runners': list(range(1, 7)), 'scratched': [6]}, 'scratched_field_mismatch'),
        ({'runners': list(range(1, 7)), 'scratched': [6, 6]}, 'runner_mismatch'),
    ]:
        snap['field'] = {'1': field}
        result = b.compute_stage2(arm, {'day': day}, race, None)
        assert result['pi'] is None and result['p'] is None
        assert result['source']['skip_reason'] == expected
