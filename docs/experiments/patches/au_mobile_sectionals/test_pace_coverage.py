"""Synthetic field information only. No real receipts, runners or results."""
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_prerace_cells import run
import pace_coverage as p
from test_rq_card_preview import example, NOW


def prior_data(dist=1000):
    record = run(k=40, distance=dist)
    record.update(track='Cairns', pos=1, starters=6, condition="Good 4")
    history = {record['date']: [('cairns', 7, dist, 1, 6, 'Good/Firm', '', '')]}
    positions = {record['date']: dict(starters=6, pos800=2)}
    return [record], history, positions


def test_early_position_is_not_a_200m_clock():
    rows, history, pos = prior_data(1050)
    reason, (day, track, n, d, flags) = p._prior(p.TODAY, rows, history, pos)
    assert reason == "matched" and 'exact_first_200' not in flags
    assert 'position_first_100_to_400' in flags
    for dist in (850, 1600):
        flags = p._prior(p.TODAY, *prior_data(dist))[1][-1]
        assert 'position_at_800' in flags and 'position_first_100_to_400' not in flags


@pytest.mark.parametrize('fault', ['duplicate', 'unknown', 'same_day', 'other_track', 'wrong_rank',
                                   'surface', 'bad_starters', 'absent', 'newer_guide', 'newer_mobile'])
def test_no_fallback_to_older_usable_sectionals(fault):
    rows, history, pos = prior_data()
    when = rows[0]['date']
    if fault == 'duplicate':
        history[when].append(history[when][0])
    elif fault == 'unknown':
        rows.append(rows[0])
    elif fault == 'same_day':
        rows.append(dict(rows[0], date=p.TODAY))
    elif fault == 'other_track':
        rows[0]['track'] = 'Mackay'
    elif fault == 'wrong_rank':
        rows[0]['pos'] = 2
    elif fault == 'surface':
        rows[0]['condition'] = 'Heavy 9'
    elif fault == 'bad_starters':
        pos[when]['starters'] = 7
    elif fault == 'absent':
        rows.clear()
    elif fault == 'newer_guide':
        pos['2026-11-22'] = pos[when]
    elif fault == 'newer_mobile':
        rows.append(dict(rows[0], date='2026-11-22'))
    assert p._prior(p.TODAY, rows, history, pos)[1] is None


def test_latest_rq_event_requires_same_distance_place_and_date():
    rows, history, pos = prior_data()
    runners = {1: {'name': 'Silver Cup', 'runs': rows}}
    name = p.ft._norm('Silver Cup')
    def count(day, num=7, dist=1000):
        trace = {1: dict(event=(day, num), distance=dist)}
        return p._known(runners, {(name, 1): history}, {name: pos}, trace)[0]
    day = rows[0]['date']
    assert count(day)['same_latest_rq_event'] == 1
    assert not count('2026-08-01')['same_latest_rq_event']
    assert not count(day, num=6)['same_latest_rq_event']
    assert not count(day, dist=1100)['same_latest_rq_event']


def test_historical_scan_requires_a_single_manifest_with_both_clocks(monkeypatch, tmp_path):
    root = tmp_path/'Archive'
    root.mkdir()
    meeting = root/'2026-11-12 Cairns Race 1-2'
    meeting.mkdir()
    for i in ('earlier', 'later'):
        (meeting/i).mkdir()
        (meeting/i/'manifest.json').write_text('{}')
    register = {'earlier': SimpleNamespace(files={}, completed=NOW),
                'later': SimpleNamespace(files={'Race_Start_Times.sealed.json': {}}, completed=None)}
    monkeypatch.setattr(p.ft, 'dev_roster', lambda d: {('2026-11-12', 'cairns', 1): {'example'}})
    monkeypatch.setattr(p.ft.audit, 'is_excluded', lambda *args: False)
    monkeypatch.setattr(p, 'prediction_snapshot_dir', lambda f: f)
    monkeypatch.setattr(p.ft.audit, '_seal', lambda f, x: register[x.parent.name])
    info = p.inventory(tmp_path, 'demo')
    assert info['without_both_fields'] == info['any_timetable'] == info['any_completion'] == 1
    assert info['registered'] == 2 and not info.get('any_both')


@pytest.mark.parametrize('fault', ['', 'after', 'duplicated', 'swapped', 'wrong_guide'])
def test_roster_and_source_clocks_must_match(monkeypatch, fault):
    card, linked, race, public = example()
    frozen = SimpleNamespace(now=lambda zone: NOW)
    monkeypatch.setattr(p, 'datetime', frozen)
    fields = 'RACE 2 — 900m\n[1] Silver Cup (5)\nCairns R7 2026-11-10 1000m cond:Good 4 starters:6 finish:1/6 2nd@800m'
    if fault == 'wrong_guide':
        fields = fields.replace('Silver Cup', 'Other')
    seal = SimpleNamespace(created=NOW-timedelta(minutes=10), completed=NOW-timedelta(minutes=9),
                           files={'Demo Race 2 Formguide.md': {}}, verified=lambda name: fields.encode())
    rows, _, _ = prior_data()
    pages = [dict(event_id=5, venue='Cairns', race=2, day=p.TODAY, runners=[
        dict(number=1, name='Silver Cup', runs=rows)], fetched_at=(NOW-timedelta(minutes=8)).isoformat())]
    races = [dict(date=p.TODAY, venue='Cairns', race=2, distance='900m', seal=seal, jump=card['start'],
                  rows=[dict(n=1, name='Silver Cup')])]
    slots = {'events': {'2': {'id': 5}}, 'races': {'2': race['start_time']}}
    if fault == 'after':
        pages[0]['fetched_at'] = (NOW+timedelta(minutes=1)).isoformat()
    if fault == 'duplicated':
        pages.append(pages[0])
    if fault == 'swapped':
        pages[0]['runners'][0]['name'] = 'Other'
    counts, complete = p.preview([card], {}, races, pages, public, slots, NOW)
    assert not counts.get('timely_at_score_fields')
    if not fault:
        assert counts['verified_fields'] == counts['matched'] == complete['complete_position_at_800'] == 1
    else:
        assert not counts.get('verified_fields')
