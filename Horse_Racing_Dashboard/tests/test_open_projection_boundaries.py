"""Synthetic boundary checks without loading any runtime data roots."""
import ast
import copy
import math
import sys
import types
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest


@pytest.fixture
def upgrade(monkeypatch):
    path = Path(__file__).resolve().parents[1] / 'generate_static.py'
    tree = ast.parse(path.read_text())
    func = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == '_upgrade_open_projections')
    module = types.ModuleType('services.model_prob_display')
    module.race_probabilities = lambda *a, **k: {}
    monkeypatch.setitem(sys.modules, 'services.model_prob_display', module)
    ns = {'datetime': datetime, 'ZoneInfo': ZoneInfo, 'math': math, 'copy': copy, 'Path': Path,
          'discover_meetings': lambda: []}
    fields = next(n for n in tree.body if isinstance(n, ast.Assign)
                  and isinstance(n.targets[0], ast.Name) and n.targets[0].id == "L200C_FIELDS")
    exec(compile(ast.Module(body=[fields, func], type_ignores=[]), str(path), 'exec'), ns)
    return ns


def sample(ticket=None):
    meta = {'date': '2099-01-01', 'venue': 'Example', 'region': 'hkjc'}
    race = {'race_number': 1, 'start_time': 1000, 'horses': [{'horse_number': 1, 'rank': 1}],
            'ticket_preview': ticket, 'exotic_shadow': {'Q': [{'odds': 10}]},
            'au_exotic_shadow': {'status': 'ok'}}
    return {'meetings': [meta], 'races': {'2099-01-01|Example':
        {'meeting': dict(meta), 'races_by_analyst': {'a': [race]}}}}, race


@pytest.mark.parametrize('ticket', [None, 'bad', {}, {'pools': {}, 'start_at': 'invalid'},
                                  {'pools': {}, 'start_at': '1970-01-01T00:00:01+00:00'},
                                  {'unavailable': True}])
def test_missing_folder_clears_unverified_open_records(upgrade, ticket):
    data, race = sample(ticket)
    upgrade['_upgrade_open_projections'](data, now=0)
    assert not {'ticket_preview', 'exotic_shadow', 'au_exotic_shadow'} & race.keys()
    assert race['horses'][0]['rank'] == 1


@pytest.mark.parametrize('mismatch', [False, True])
def test_ambiguous_folder_or_metadata_is_not_trusted(upgrade, mismatch):
    data, race = sample()
    if mismatch:
        data['races']['2099-01-01|Example']['meeting']['venue'] = 'Other'
    else:
        candidate = types.SimpleNamespace(date='2099-01-01', venue='Example',
                                          region=types.SimpleNamespace(value='hkjc'))
        upgrade['discover_meetings'] = lambda: [candidate, candidate]
    upgrade['_upgrade_open_projections'](data, now=0)
    assert 'exotic_shadow' not in race


def test_started_history_and_verified_current_preview_stay_intact(upgrade):
    data, race = sample({'pools': {'Q': {'rows': [{}]}, 'QP': {'rows': [{}]}}, 'fixed': False,
                         'start_at': '1970-01-01T00:16:40+00:00'})
    original = copy.deepcopy(race)
    upgrade['_upgrade_open_projections'](data, now=0)
    assert race == original
    race['ticket_preview'] = None
    original = copy.deepcopy(race)
    upgrade['_upgrade_open_projections'](data, now=1000)
    assert race == original


def test_valid_match_can_repopulate_after_clearing(upgrade):
    data, race = sample()
    candidate = types.SimpleNamespace(date='2099-01-01', venue='Example',
                                      region=types.SimpleNamespace(value='hkjc'))
    upgrade['discover_meetings'] = lambda: [candidate]
    def attach(_meeting, _meta, payload, *, snapshot_retry):
        assert snapshot_retry
        current = payload['races_by_analyst']['a'][0]
        assert 'exotic_shadow' not in current
        current['ticket_preview'] = {'pools': {'Q': {'rows': [{}]}, 'QP': {'rows': [{}]}}, 'fixed': False,
                                     'start_at': '1970-01-01T00:16:40+00:00'}
        current['exotic_shadow'] = {'verified': True}
    upgrade['_attach_meeting_context'] = attach
    upgrade['_upgrade_open_projections'](data, now=0)
    assert race['exotic_shadow'] == {'verified': True}
    assert race['horses'][0]['rank'] == 1


@pytest.mark.parametrize('notice,kept', [('blend_uncalibrated', True), ('awaiting_fit', False)])
def test_blended_race_keeps_independent_sealed_shadow_on_publication(upgrade, notice, kept):
    data, race = sample({'unavailable': True, 'notice': notice})
    data['meetings'][0]['region'] = data['races']['2099-01-01|Example']['meeting']['region'] = 'au'
    upgrade['discover_meetings'] = lambda: [types.SimpleNamespace(
        date='2099-01-01', venue='Example', region=types.SimpleNamespace(value='au'), folder_paths={})]
    def attach(_meeting, _meta, payload, *, snapshot_retry):
        assert snapshot_retry
        current = payload['races_by_analyst']['a'][0]
        current['ticket_preview'] = {'unavailable': True, 'notice': notice}
        current['au_exotic_shadow'] = {'status': 'ok', 'sealed': True}
    upgrade['_attach_meeting_context'] = attach
    upgrade['_upgrade_open_projections'](data, now=0)
    assert race['ticket_preview'] == {'unavailable': True, 'notice': notice}
    assert (race.get('au_exotic_shadow') == {'status': 'ok', 'sealed': True}) is kept


@pytest.mark.parametrize('region', ['hkjc', 'au'])
@pytest.mark.parametrize('condition', [
    'ok', 'started', 'venue', 'date', 'region', 'wrong_type', 'past_start',
    'future_start', 'naive', 'no_start', 'bad_start', 'empty', 'abandoned',
])
def test_complete_ticket_binds_meeting_and_clock_even_without_folder(upgrade, region, condition):
    ticket = {'pools': {'Q': {'rows': [{'numbers': ['1', '2']}]},
                        'QP': {'rows': [{'numbers': ['1', '3']}]}},
              'fixed': region == 'au', 'start_at': '1970-01-01T00:16:40+00:00'}
    data, race = sample(ticket)
    published = data['races']['2099-01-01|Example']
    data['meetings'][0]['region'] = 'Australia' if region == 'au' else region
    published['meeting']['region'] = region
    if condition in ('venue', 'date', 'region'):
        published['meeting'][condition] = 'other'
    if condition == 'wrong_type':
        published['meeting'] = ['wrong']
    if condition == 'started':
        published['meeting'] = {}
    if condition == 'empty':
        race['horses'] = []
    if condition == 'abandoned':
        race['abandoned'] = True
    clocks = {'past_start': '1970-01-01T00:16:39Z', 'future_start': '1970-01-01T00:16:41Z',
              'naive': '1970-01-01T00:16:40', 'bad_start': 'not a time'}
    if condition in clocks:
        ticket['start_at'] = clocks[condition]
    if condition == 'no_start':
        ticket.pop('start_at')
    expected = copy.deepcopy(race)
    if condition not in ('ok', 'started'):
        for key in ('ticket_preview', 'exotic_shadow', 'au_exotic_shadow'):
            expected.pop(key)
    upgrade['_upgrade_open_projections'](data, now=1000 if condition == 'started' else 999)
    assert race == expected


def test_discovery_failure_does_not_abort_publication(upgrade, capsys):
    data, race = sample()
    def broken():
        raise PermissionError('unreadable')
    upgrade['discover_meetings'] = broken
    upgrade['_upgrade_open_projections'](data, now=0)
    assert 'ticket_preview' not in race
    assert '⚠️' in capsys.readouterr().out


def test_retry_replaces_the_whole_l200c_record_in_an_open_projection(upgrade):
    data, race = sample()
    horse = race["horses"][0]
    horse.update(l200c_delta=3, l200c_c=2, l200c_d=1)
    upgrade["discover_meetings"] = lambda: [types.SimpleNamespace(date="2099-01-01", venue="Example",
                                                                  region=types.SimpleNamespace(value="hkjc"))]
    def attach(m, meta, payload, **kwargs):
        fresh = payload["races_by_analyst"]["a"][0]["horses"][0]
        fresh.pop("l200c_c")
        fresh.pop("l200c_d")
        fresh["l200c_delta"] = 0
    upgrade["_attach_meeting_context"] = attach
    upgrade["_upgrade_open_projections"](data, now=999)
    assert horse == {"horse_number": 1, "rank": 1, "l200c_delta": 0}
