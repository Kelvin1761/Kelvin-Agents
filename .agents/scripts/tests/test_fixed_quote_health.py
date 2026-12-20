import copy
import importlib.util
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / '.agents/skills/au_racing'))
import sb_exotic_price as sb
from sb_http_fetch import fixed_win_source

spec = importlib.util.spec_from_file_location('fixed_quote_health', ROOT / '.agents/scripts/fixed_quote_health.py')
health = importlib.util.module_from_spec(spec); spec.loader.exec_module(health)
NOW = datetime(2026, 12, 19, 1, tzinfo=timezone.utc)  # Sydney noon
OFF = NOW + timedelta(minutes=30)
DAY = '2026-12-19'
NAMES = ['Alpha', 'Beta', 'Gamma', 'Delta']


def valid_race(*, underround=False):
    event = {'id': 123, 'raceNumber': 2, 'startTime': int(OFF.timestamp()), 'externalId': 'event',
             'markets': [{'name': 'Win or Place', 'statusCode': 'A', 'selections': [
                 {'name': n, 'runnerNumber': i, 'statusCode': 'A',
                  'prices': [{'priceCode': 'L', 'winPrice': 10.0 if underround else 2.5 + .3*i}]}
                 for i, n in enumerate(NAMES, 1)]}],
             'srmExoticsMarketList': [{'name': 'Top 2', 'externalId': 'market', 'selections': [
                 {'name': n, 'externalId': f'outcome{i}'} for i, n in enumerate(NAMES, 1)]}]}
    card = {'racecardEvent': event}
    card['_fixed_win_source'] = fixed_win_source(event, DAY, 'Test', 123, 2, NOW.isoformat())
    q = sb.Quoter(card, clock=lambda: NOW, start=OFF, request=lambda *_: {
        'price': {'quotationId': 'q1', 'minimumPrice': {'numerator': 4, 'denominator': 1}}})
    quote, reason = q.quote('Q', [1, 2]); assert reason is None
    proof = sb.fixed_q_evidence(card, [1, 2], quote, sealed=NOW, start=OFF, request_body=q.last_request)
    return {'status': 'ok', 'sealed_at': NOW.isoformat(), 'race_start': OFF.isoformat(),
            'runners': [{'no': i, 'name': n} for i, n in enumerate(NAMES, 1)],
            'Q': [{**quote, 'combo': [1, 2]}], 'fixed_q_evidence': proof}


def folder(tmp_path):
    p = tmp_path / f'{DAY} Test Race 2-2'; p.mkdir(); return p


def save(p, race, *, generated=NOW):
    (p / 'AU_Exotic_Shadow.json').write_text(json.dumps({'generated_at': generated.isoformat(), 'races': {'2': race}}))


def run(p, *, now=NOW): return health.audit([p], day=DAY, now=now)


def test_real_production_binding_multiple_prices_and_aggregate_only(tmp_path):
    p = folder(tmp_path); race = valid_race()
    race['Q'].append({'combo': [2, 3], 'price': 6, 'quotation_id': 'q2'})
    save(p, race)
    result = run(p)
    assert result['race_states'] == {'verified_fresh': 1}
    assert result['fresh_verified_math'] == {'math_usable': 1}
    assert result['races_expected'] == 1
    output = json.dumps(result)
    assert all(value not in output for value in ('Alpha', 'q1', 'outcome1', str(p)))


@pytest.mark.parametrize('pool', ['Q', 'Exacta'])
def test_reused_id_is_invalid(tmp_path, pool):
    p = folder(tmp_path); race = valid_race()
    race.setdefault(pool, []).append({'combo': [2, 3], 'price': 6, 'quotation_id': 'q1'})
    save(p, race)
    assert run(p)['race_states'] == {'evidence_invalid': 1}


def test_underround_is_identity_verified_but_math_unavailable(tmp_path):
    p = folder(tmp_path); save(p, valid_race(underround=True))
    result = run(p)
    assert result['race_states'] == {'verified_fresh': 1}
    assert result['fresh_verified_math'] == {'underround': 1}


def test_stale_legacy_missing_quote_and_unsealed(tmp_path):
    p = folder(tmp_path); race = valid_race(); save(p, race)
    assert run(p, now=NOW + timedelta(seconds=61))['race_states'] == {'verified_stale': 1}
    legacy = copy.deepcopy(race); legacy.pop('fixed_q_evidence'); save(p, legacy)
    assert run(p)['race_states'] == {'legacy_price_unverified': 1}
    legacy['Q'][0]['price'] = None; legacy['Q'][0]['price_reason'] = 'unopened_or_unknown'
    save(p, legacy)
    assert run(p)['race_states'] == {'quote_unavailable_unknown': 1}
    legacy.pop('sealed_at'); save(p, legacy)
    assert run(p)['race_states'] == {'unsealed': 1}
    legacy['sealed_at'] = NOW.isoformat(); legacy['fixed_q_evidence'] = {'version': 1}; save(p, legacy)
    assert run(p)['race_states'] == {'legacy_evidence_unverified': 1}


def test_absent_stale_and_unreadable_board_and_cutoff(tmp_path):
    p = folder(tmp_path)
    assert run(p)['race_states'] == {'board_missing': 1}
    save(p, valid_race(), generated=NOW - timedelta(days=1))
    assert run(p)['race_states'] == {'board_stale': 1}
    (p / 'AU_Exotic_Shadow.json').unlink()
    (p / 'AU_Exotic_Shadow.json').symlink_to('/nonexistent')
    assert run(p)['race_states'] == {'board_unreadable': 1}
    (p / 'AU_Exotic_Shadow.json').unlink()
    before = datetime(2026, 12, 18, 23, tzinfo=timezone.utc)  # 10:00 Sydney
    save(p, {'status': 'unavailable'}, generated=before)
    assert run(p, now=before)['race_states'] == {'before_cutoff': 1}


def test_date_folders_and_unknown_numbers_fail_closed(tmp_path):
    p = folder(tmp_path)
    with pytest.raises(ValueError): health.audit([p, p], day=DAY, now=NOW)
    with pytest.raises(ValueError): health.audit([p], day=DAY, now=NOW.replace(tzinfo=None))
    with pytest.raises(ValueError): health.audit([p], day='2026-12-18', now=NOW)
    save(p, valid_race(), generated=NOW + timedelta(seconds=1))
    assert run(p)['race_states'] == {'board_clock_invalid': 1}

def _schedule(p, **changes):
    data = dict(source='sportsbet-allracing', venue='Test', fetched_at=NOW.isoformat(),
                races={'2': int(OFF.timestamp())}, abandoned=[])
    data.update(changes)
    (p / 'Race_Start_Times.json').write_text(json.dumps(data))


def test_estimated_catalogue_windows_keep_unsealed_denominator(tmp_path):
    p = tmp_path / f'{DAY} Test Race 1-5'
    p.mkdir()
    now = int(NOW.timestamp())
    _schedule(p, races={'1': now-1, '2': now, '3': now+4500, '4': now+4501}, abandoned=[5])
    report = run(p)
    expected = {'started': 2, 'within_catalogue_window': 1, 'ahead_of_catalogue': 1, 'abandoned': 1}
    assert report['race_states'] == {'board_missing': 5}
    assert report['catalogue_timing_estimate'] == report['missing_or_unsealed_by_window'] == expected
    save(p, {'status': 'unavailable'})
    report = run(p)
    assert report['race_states'] == {'race_missing': 4, 'unsealed': 1}
    assert report['missing_or_unsealed_by_window'] == expected


@pytest.mark.parametrize('change', [
    {'source': 'other'}, {'venue': 'Elsewhere'}, {'races': {}}, {'abandoned': [2]},
    {'races': {'2': False}}, {'abandoned': [True]}, {'fetched_at': OFF.isoformat()},
    {'races': {'2': int(OFF.timestamp()) + 86400}}, {'races': {'2': float('nan')}},
    {'races': {'2': 10**30}}, {'races': {'02': int(OFF.timestamp())}},
])
def test_invalid_timetable_is_unknown_and_cannot_clear_alarm(tmp_path, change):
    p = folder(tmp_path)
    save(p, {'status': 'unavailable'})
    _schedule(p, **change)
    result = run(p)
    assert result['missing_or_unsealed_by_window'] == {'unknown_timetable': 1}
    assert result['race_states'] == {'unsealed': 1}


def test_checked_quote_does_not_require_a_schedule_guess(tmp_path):
    p = folder(tmp_path)
    save(p, valid_race())
    result = run(p)
    assert result['catalogue_timing_estimate'] == {'unknown_timetable': 1}
    assert not result['missing_or_unsealed_by_window']
    assert result['race_states'] == {'verified_fresh': 1}
    assert result['sealed_timetable_relation'] == {'unknown': 1}
    assert result['fresh_verified_math'] == {'math_usable': 1}


@pytest.mark.parametrize('schedule,relation,usable', [
    ({}, 'same', True),
    ({'races': {'2': int(OFF.timestamp()) + 35 * 60}}, 'changed', False),
    ({'races': {}, 'abandoned': [2]}, 'abandoned', False),
    ({'venue': 'Other'}, 'unknown', True),
])
def test_sealed_timetable_relation_is_separate_from_historical_evidence(tmp_path, schedule, relation, usable):
    p = folder(tmp_path)
    save(p, valid_race())
    _schedule(p, **schedule)
    result = run(p)
    assert result['race_states'] == {'verified_fresh': 1}
    assert result['sealed_timetable_relation'] == {relation: 1}
    assert result['fresh_by_timetable'] == {relation: 1}
    assert bool(result['fresh_verified_math']) is usable
    assert result['missing_or_unsealed_by_window'] == {}


def test_unsealed_and_invalid_seal_are_not_counted_as_sealed_timetable(tmp_path):
    p = folder(tmp_path)
    _schedule(p)
    for race in ({'status': 'unavailable'}, {**valid_race(), 'sealed_at': 'invalid'}):
        save(p, race)
        result = run(p)
        assert result['sealed_timetable_relation'] == {}
        assert sum(result['missing_or_unsealed_by_window'].values()) == 1


def test_sealed_relation_includes_invalid_quote_rows(tmp_path):
    p = folder(tmp_path)
    _schedule(p, races={'2': int(OFF.timestamp()) + 60})
    race = valid_race()
    race['Q'] = 'malformed'
    save(p, race)
    result = run(p)
    assert result['race_states'] == {'race_invalid': 1}
    assert result['sealed_timetable_relation'] == {'changed': 1}
    assert result['missing_or_unsealed_by_window'] == {'within_catalogue_window': 1}


def test_duplicate_json_keys_must_not_hide_missing_data(tmp_path):
    p = folder(tmp_path)
    _schedule(p)
    (p / 'AU_Exotic_Shadow.json').write_text('{"races": {}, "races": {}}')
    report = run(p)
    assert report['race_states'] == {'board_invalid': 1}
    assert report['missing_or_unsealed_by_window'] == {'within_catalogue_window': 1}

@pytest.mark.parametrize('flag', [
    {'status': 'unavailable'}, {'sealed_at': 'not-a-timestamp'},
    {'sealed_at': (NOW + timedelta(seconds=1)).isoformat()},
    {'sealed_at': (NOW - timedelta(days=1)).isoformat()},
    {'sealed_at': (NOW - timedelta(hours=2)).isoformat()},
    {'race_start': NOW.isoformat()}, {'race_start': (NOW + timedelta(days=1)).isoformat()},
])
def test_seal_must_be_possible_even_if_there_is_no_quote(tmp_path, flag):
    p = folder(tmp_path)
    _schedule(p)
    race = valid_race()
    race.pop('fixed_q_evidence')
    race.update(flag)
    save(p, race)
    out = run(p)
    assert out['race_states'] == {'invalid_seal': 1}
    assert out['missing_or_unsealed_by_window'] == {'within_catalogue_window': 1}


def test_timetable_stamp_is_descriptive_and_window_errors_are_isolated(tmp_path, monkeypatch):
    p = folder(tmp_path)
    _schedule(p, fetched_at=(NOW - timedelta(days=30)).isoformat())
    assert run(p)['oldest_timetable_stamp_age_seconds'] == 30 * 86400

    def fail(*args):
        raise RuntimeError('synthetic read failure')
    monkeypatch.setattr(health, '_window_states', fail)
    report = run(p)
    assert report['race_states'] == {'board_missing': 1}
    assert report['missing_or_unsealed_by_window'] == {'unknown_timetable': 1}
    assert report['oldest_timetable_stamp_age_seconds'] is None


@pytest.mark.parametrize("offset,key", [
    (4501, 'no_quote_ahead'), (4500, 'no_quote_in_window'), (0, 'missing_after_start')])
def test_worker_failure_context_keeps_failure_denominator_even_when_early(tmp_path, offset, key):
    p = folder(tmp_path)
    _schedule(p, races={'2': int(NOW.timestamp()) + offset})
    save(p, {'status':'unavailable','reason':'no_eligible_early_quote'})
    ctx = health.failure_context([p], day=DAY, now=NOW)
    assert ctx[key] == ctx['expected'] == ctx['unconfirmed'] == 1
    assert sum(v for k, v in ctx.items() if k not in ('expected','unconfirmed')) == 1
    assert run(p)['race_states'] == {'unsealed': 1}


def test_error_is_not_explained_away_by_future_schedule(tmp_path):
    p = folder(tmp_path)
    _schedule(p, races={'2':int(NOW.timestamp()) + 7200})
    save(p, {'status':'error', 'reason':'no_eligible_early_quote'})
    ctx = health.failure_context([p], day=DAY, now=NOW)
    assert ctx['no_quote_ahead'] == 0 and ctx['unconfirmed'] == 1
    (p / 'Race_Start_Times.json').write_text('{')
    save(p, {'status':'unavailable', 'reason':'no_eligible_early_quote'})
    ctx = health.failure_context([p], day=DAY, now=NOW)
    assert ctx['unknown_time'] == 1 and ctx['no_quote_ahead'] == 0
