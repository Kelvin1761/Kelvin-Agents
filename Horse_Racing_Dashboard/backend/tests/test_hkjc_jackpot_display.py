"""Synthetic dashboard projection; no filesystem data, transport or credentials."""
import copy
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from models.race import Meeting, Region
from services.hkjc_jackpot_display import attach_jackpot

HK = timezone(timedelta(hours=8))
NOW = datetime(2026, 12, 20, 10, tzinfo=HK)
FIRST = datetime(2026, 12, 20, 12, 30, tzinfo=HK)
STARTS = {str(i): int((FIRST + timedelta(minutes=30 * (i - 1))).timestamp()) for i in range(1, 7)}


def receipt():
    def row(legs, **extra):
        return {'ordinal': 1, 'legs': legs, 'jackpot_hkd': 0, 'estimated_dividend_hkd': 1000, **extra}
    return {'date': '2026-12-20', 'venue': '沙田', 'races': 6, 'first_race_at': FIRST.isoformat(),
            'observed_at': NOW.isoformat(), 'pre_race_observation': True, 'starts': dict(STARTS),
            'estimated_not_guaranteed': True, 'secret': 'not-for-display',
            'pools': {'孖T': [row([1, 2], noise='private')], '三T': [row([2, 3, 4])],
                      '六環彩': [row([1, 2, 3, 4, 5, 6], dividend_kind='six_up_all_winners')]}}


def meeting(folders=None, region=Region.HKJC):
    return Meeting(date='2026-12-20', venue='ShaTin', region=region, folder_paths=folders or {
        'Kelvin': '/synthetic/2026-12-20_ShaTin (Kelvin)', 'Heison': '/synthetic/2026-12-20 Sha Tin (Heison)'})


def run(*, records=None, now=NOW, starts=None, obj=None, alias=True):
    obj = obj or meeting()
    meta = {'date': obj.date, 'venue': obj.venue, 'jackpot_summary': {'stale': True}}
    races = {'meeting': meta if alias else dict(meta), 'races_by_analyst': {'Kelvin': [{'race_number': 1}]}}
    records = records if records is not None else [receipt(), receipt()]
    calls = []
    def reader(folder, *, root, now):
        calls.append(folder)
        return records[len(calls) - 1]
    attach_jackpot(obj, meta, races, STARTS if starts is None else starts, now=now, root=Path('/synthetic'), reader=reader)
    return meta, races, calls


def test_valid_projects_once_drops_private_data_and_does_not_mutate_races():
    meta, races, calls = run()
    assert len(calls) == 2
    assert races['meeting'] is not meta and 'jackpot_summary' not in races['meeting']
    assert races['races_by_analyst'] == {'Kelvin': [{'race_number': 1}]}
    value = meta['jackpot_summary']
    assert value['pools']['孖T'][0]['jackpot_hkd'] == 0
    assert value['pools']['六環彩'][0]['dividend_kind'] == 'six_up_all_winners'
    assert 'secret' not in value and 'starts' not in value and 'pre_race_observation' not in value
    assert 'noise' not in value['pools']['孖T'][0]


@pytest.mark.parametrize('mutate', [
    lambda x: x.update(date='2026-12-19'),
    lambda x: x.update(venue='跑馬地'),
    lambda x: x.update(races=5),
    lambda x: x.update(observed_at='2026-12-20T10:00:00'),
    lambda x: x.update(observed_at='2026-12-20T10:00:01+08:00'),
    lambda x: x.update(observed_at='2026-12-19T23:00:00+08:00'),
    lambda x: x.update(first_race_at='2026-12-20T12:31:00+08:00'),
    lambda x: x.update(pre_race_observation=False),
    lambda x: x['starts'].pop('2'),
    lambda x: x['pools']['六環彩'][0].update(dividend_kind='ordinary'),
    lambda x: x['pools']['孖T'][0].update(jackpot_hkd=True),
])
def test_wrong_or_missing_evidence_is_hidden(mutate):
    bad = receipt(); mutate(bad)
    meta, races, _ = run(records=[bad, bad], alias=False)
    assert 'jackpot_summary' not in meta and 'jackpot_summary' not in races['meeting']


def test_all_folders_must_agree_and_incomplete_timetable_is_hidden():
    a, b = receipt(), receipt(); b['pools']['孖T'][0]['jackpot_hkd'] = 1
    assert 'jackpot_summary' not in run(records=[a, b])[0]
    assert 'jackpot_summary' not in run(starts={'1': STARTS['1']})[0]


def test_time_window_and_folder_identity():
    for now in (FIRST, FIRST + timedelta(minutes=1), NOW - timedelta(days=1), NOW.replace(tzinfo=None)):
        assert 'jackpot_summary' not in run(now=now)[0]
    wrong = meeting({'Kelvin': '/synthetic/2026-12-19_ShaTin (Kelvin)'})
    assert 'jackpot_summary' not in run(obj=wrong)[0]
    wrong = meeting({'Kelvin': '/synthetic/2026-12-20_HappyValley (Kelvin)'})
    assert 'jackpot_summary' not in run(obj=wrong)[0]
    assert 'jackpot_summary' not in run(obj=meeting(region=Region.AU))[0]


def test_unavailable_reader_clears_cached_value():
    obj = meeting({'Kelvin': '/synthetic/2026-12-20_ShaTin (Kelvin)'})
    meta = {'date': obj.date, 'venue': obj.venue, 'jackpot_summary': 1}
    races = {'meeting': meta}
    def reader(*args, **kwargs):
        raise OSError('unavailable')
    attach_jackpot(obj, meta, races, STARTS, now=NOW, reader=reader)
    assert 'jackpot_summary' not in meta and 'jackpot_summary' not in races['meeting']


def test_snapshot_refresh_clears_cached_amounts_without_repricing():
    from services.hkjc_jackpot_display import refresh_jackpots
    m = meeting()
    old = {'date': m.date, 'region': 'hkjc', 'venue': m.venue, 'first_start': STARTS['1'],
           'jackpot_summary': {'stale': True}}
    races = [{'race_number': n, 'start_time': ts, 'ticket_preview': {'untouched': True}}
             for n, ts in STARTS.items()]
    published = {'meeting': dict(old), 'races_by_analyst': {'Kelvin': races, 'Heison': copy.deepcopy(races)}}
    data = {'meetings': [old], 'races': {m.date + '|' + m.venue: published}}
    before = copy.deepcopy(published['races_by_analyst'])

    def update(meetings=(m,), clock=NOW):
        refresh_jackpots(data, lambda: list(meetings), now=clock, reader=lambda *a, **kw: receipt())
        assert not published['meeting'].get('jackpot_summary')
        return old.get('jackpot_summary')

    assert update()['observed_at'] == NOW.isoformat()
    assert update(()) is None
    assert update((m, m)) is None
    assert update()
    assert update(clock=FIRST) is None
    assert update() and published['races_by_analyst'] == before
    published['races_by_analyst']['Heison'][0]['start_time'] += 60
    assert update() is None
    published['races_by_analyst']['Heison'][0]['start_time'] -= 60
    assert update()
    races[-1]['abandoned'] = True
    assert update() is None


def test_refresh_matches_unique_canonical_venue_across_sources():
    from services.hkjc_jackpot_display import refresh_jackpots
    m = meeting()
    item = {'date': m.date, 'region': 'hkjc', 'venue': 'Sha Tin', 'first_start': STARTS['1']}
    races = [{'race_number': n, 'start_time': ts} for n, ts in STARTS.items()]
    nested = {**item, 'venue': '沙田'}
    group = {'meeting': nested, 'races_by_analyst': {'Kelvin': races}}
    data = {'meetings': [item], 'races': {m.date + '|ShaTin': group}}
    def update(candidates):
        refresh_jackpots(data, lambda: candidates, now=NOW, reader=lambda *a, **kw: receipt())
        return item.get('jackpot_summary')
    assert update([m])
    duplicate = meeting(); duplicate.venue = 'Sha Tin'
    assert update([m, duplicate]) is None
    assert update([m])
    data['races'][m.date + '|沙田'] = copy.deepcopy(group)
    assert update([m]) is None
    del data['races'][m.date + '|沙田']
    nested['venue'] = '跑馬地'
    assert update([m]) is None
