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
             'markets': [{'name': 'Win or Place', 'selections': [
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
