"""Synthetic discovery -> quote -> proof -> dashboard, no provider access."""
import copy
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
for p in (ROOT / '.agents/skills/au_racing', ROOT / '.agents/skills/au_racing/au_daily_auto',
          ROOT / '.agents/skills/shared_racing/scripts', ROOT / 'Horse_Racing_Dashboard/backend'):
    sys.path.insert(0, str(p))
import sb_exotic_price as sb
import au_exotic_shadow as shadow
from fixed_q_evidence import validate, _digest
from fixed_q_diagnostic import audit_adjacent_quote
from services import au_exotic_display as display, ticket_display as tickets

NOW = datetime(2026, 12, 19, 3, tzinfo=timezone.utc)
OFF = NOW + timedelta(minutes=30)
NAMES = ['Alpha', 'Beta', 'Gamma', 'Delta']
REAL_LIMITER = sb.RaceRequests


def event():
    return {'id': 123, 'raceNumber': 2, 'startTime': int(OFF.timestamp()), 'externalId': 'event-1',
            'markets': [{'name': 'Win or Place', 'selections': [
                {'name': n, 'runnerNumber': i, 'statusCode': 'A', 'prices': [
                    {'priceCode': 'L', 'winPrice': 2.5 + i * .3}]} for i, n in enumerate(NAMES, 1)]}],
            'srmExoticsMarketList': [{'name': 'Top 2', 'externalId': 'm2', 'selections': [
                {'name': n, 'externalId': f'o{i}'} for i, n in enumerate(NAMES, 1)]}]}


def produce(monkeypatch, *, e=None, age=0, pair=None, roster=None):
    event_data = e or event()
    tick = [NOW]
    calls = []
    discovery = {'dates': [{'sections': [{'raceType': 'horse', 'meetings': [
        {'regionName': 'Australia', 'name': 'Test', 'events': [{'id': 123, 'raceNumber': 2}]}]}]}]}
    def request(url, body=None):
        calls.append((url, body))
        if 'AllRacing/' in url: return discovery
        if 'RacecardWithContext' in url: return {'racecardEvent': copy.deepcopy(event_data)}
        tick[0] += timedelta(seconds=age)
        return {'price': {'quotationId': 'q1', 'minimumPrice': {'numerator': 4, 'denominator': 1}}}
    monkeypatch.setattr(sb, 'RaceRequests', lambda **kw: REAL_LIMITER(**kw, request=request, sleep=lambda _: None))
    r = {'status': 'ok', 'source': 'early_market', 'field_source': 'sb_status',
         'sealed_at': NOW.isoformat(), 'race_start': OFF.isoformat(), 'quote_captured_at': NOW.isoformat(),
         'runners': roster or [{'no': i, 'name': n} for i, n in enumerate(NAMES, 1)],
         'Q': [{'combo': pair or [1, 2], 'p': .3}], 'Exacta': [], 'Trifecta': [], 'Duet': []}
    shadow._price_combinations(r, Path('2026-12-19 Test Race 2-2'), 2, OFF, lambda: tick[0])
    return r, calls


def verdict(r):
    return validate(r['fixed_q_evidence'], r, r['Q'][0], day='2026-12-19', venue='Test', race_number=2)


def render(monkeypatch, r):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None): return NOW
    monkeypatch.setattr(display, 'datetime', Clock)
    field = {i: {'horse_name': n} for i, n in enumerate(NAMES, 1)}
    race = {'race_number': 2, 'horses': [{'horse_number': i, **v} for i, v in field.items()]}
    display.attach_au_exotic(race, Path('2026-12-19 Test Race 2-2'), 2, board={'races': {'2': r}})
    dist = {'Q': {(1, 2): .3}, 'QP': {(1, 2): .5}, 'Trifecta': {(1, 2, 3): .1}}
    return tickets._attach_prices(race, field, dist, OFF, 'au', None,
                                  meta={'date': '2026-12-19', 'venue': 'Test'}, now=NOW)


def test_full_transport_produces_bound_verified_diagnostic(monkeypatch):
    r, calls = produce(monkeypatch)
    assert len(calls) == 3
    assert calls[2][1]['outcomesExternalIds'] == [
        {'marketExternalId': 'm2', 'outcomeExternalId': 'o1'},
        {'marketExternalId': 'm2', 'outcomeExternalId': 'o2'}]
    assert verdict(r)['pair'] == (1, 2)
    result = audit_adjacent_quote(r, r['Q'][0], day='2026-12-19', venue='Test', race_number=2)
    assert result['diagnostic_only'] is True and result['elapsed_seconds'] == 0
    assert render(monkeypatch, r)['fixed_q_evidence']['status'] == 'verified'


def test_stale_and_after_start(monkeypatch):
    r, _ = produce(monkeypatch, age=61)
    with pytest.raises(ValueError, match='chronology'): verdict(r)
    monkeypatch.undo()
    r, _ = produce(monkeypatch, age=1800)
    assert 'fixed_q_evidence' not in r and r['Q'][0].get('price') is None


def test_tote_and_scratch_block_comparable_evidence(monkeypatch):
    e = event(); e['markets'][0]['selections'][3]['prices'][0]['priceCode'] = 'NTL'
    r, _ = produce(monkeypatch, e=e)
    with pytest.raises(ValueError, match='fixed price'): verdict(r)
    monkeypatch.undo()
    e = event(); e['markets'][0]['selections'][0]['statusCode'] = 'S'
    r, calls = produce(monkeypatch, e=e)
    assert len(calls) == 2 and 'fixed_q_evidence' not in r


def test_wrong_race_or_identity_conflict_rejected(monkeypatch):
    e = event(); e['raceNumber'] = 3
    r, calls = produce(monkeypatch, e=e)
    assert len(calls) == 2 and 'fixed_q_evidence' not in r
    monkeypatch.undo()
    e = event(); e['markets'][0]['selections'][1]['name'] = 'Alpha'
    r, calls = produce(monkeypatch, e=e)
    assert len(calls) == 2 and 'fixed_q_evidence' not in r


def test_aware_minute_only_time_must_not_prove_precise_capture(monkeypatch):
    r, _ = produce(monkeypatch)
    evidence = r['fixed_q_evidence']
    evidence['source']['captured_at'] = '2026-12-19T03:00+00:00'
    evidence['sha256'] = _digest({k: v for k, v in evidence.items() if k != 'sha256'})
    with pytest.raises(ValueError): verdict(r)


def test_valid_full_underround_book_is_not_auditable_by_strict_devig(monkeypatch):
    e = event()
    for selection in e['markets'][0]['selections']:
        selection['prices'][0]['winPrice'] = 10.0
    r, _ = produce(monkeypatch, e=e)
    assert verdict(r)['pair'] == (1, 2)
    from devig import UnderroundError
    with pytest.raises(UnderroundError):
        audit_adjacent_quote(r, r['Q'][0], day='2026-12-19', venue='Test', race_number=2)


def test_two_quotes_hide_otherwise_valid_bound_pair_from_coverage(monkeypatch, tmp_path):
    import json
    from fixed_q_diagnostic import price_coverage
    r, _ = produce(monkeypatch)
    assert verdict(r)['pair'] == (1, 2)
    r['Q'].append({'combo': [2, 3], 'price': 6.0, 'quotation_id': 'q2',
                   'price_captured_at': NOW.isoformat()})
    folder = tmp_path / '2026-12-19 Test Race 2-2'; folder.mkdir()
    (folder / 'AU_Exotic_Shadow.json').write_text(json.dumps({'races': {'2': r}}))
    result = price_coverage(tmp_path)
    assert result['counts']['quoted_Q'] == 2
    assert result['adjacent_verified'] == 1
    assert result['adjacent_valid'] == 1


def test_underround_counts_verified_separately_from_computable(monkeypatch, tmp_path):
    import json
    from fixed_q_diagnostic import price_coverage
    e = event()
    for selection in e['markets'][0]['selections']:
        selection['prices'][0]['winPrice'] = 10.0
    r, _ = produce(monkeypatch, e=e)
    folder = tmp_path / '2026-12-19 Test Race 2-2'; folder.mkdir()
    (folder / 'AU_Exotic_Shadow.json').write_text(json.dumps({'races': {'2': r}}))
    result = price_coverage(tmp_path)
    assert result['adjacent_verified'] == 1
    assert result['adjacent_valid'] == 0
    assert result['adjacent_excluded']['underround'] == 1


@pytest.mark.parametrize('conflict', ['same_pair', 'reused_q_id', 'reused_other_pool'])
def test_coverage_rejects_ambiguous_binding(monkeypatch, tmp_path, conflict):
    import json
    from fixed_q_diagnostic import price_coverage
    r, _ = produce(monkeypatch)
    other = {'combo': [2, 3], 'price': 6.0, 'quotation_id': 'q2',
             'price_captured_at': NOW.isoformat()}
    if conflict == 'same_pair':
        other['combo'] = [2, 1]; r['Q'].append(other)
    elif conflict == 'reused_q_id':
        other['quotation_id'] = 'q1'; r['Q'].append(other)
    else:
        other['quotation_id'] = 'q1'; r['Exacta'].append(other)
    folder = tmp_path / '2026-12-19 Test Race 2-2'; folder.mkdir()
    (folder / 'AU_Exotic_Shadow.json').write_text(json.dumps({'races': {'2': r}}))
    result = price_coverage(tmp_path)
    assert result['adjacent_verified'] == result['adjacent_valid'] == 0
    assert result['adjacent_excluded']['invalid_binding_or_evidence'] == 1


def test_bonus_is_one_matched_pair_with_separate_model_and_market_estimates(monkeypatch):
    source, _ = produce(monkeypatch)
    source['Q'].append({'combo': [1, 3], 'price': 500, 'quotation_id': 'unbound',
                        'price_captured_at': NOW.isoformat()})
    source['Trifecta'].append({'combo': [1, 2, 3], 'price': 990, 'quotation_id': 'different-pool',
                               'price_captured_at': NOW.isoformat()})
    out = render(monkeypatch, source)
    b = out['bonus']
    assert b['pool'] == 'Q' and b['numbers'] == [1, 2] and b['compared'] == 1
    assert b['p'] == .3 and b['price'] == out['fixed_q_evidence']['price']
    assert b['market']['snr'] == pytest.approx(b['market']['harville'] * (b['price'] - 1))
    assert b['conversion'] == pytest.approx(.3 * (b['price'] - 1))
    source.pop('fixed_q_evidence')
    assert 'bonus' not in render(monkeypatch, source)


def test_underround_has_identity_but_no_diagnostic_bonus(monkeypatch):
    e = event()
    for sel in e['markets'][0]['selections']:
        sel['prices'][0]['winPrice'] = 100.0
    source, _ = produce(monkeypatch, e=e)
    out = render(monkeypatch, source)
    assert out['fixed_q_evidence']['status'] == 'verified'
    assert 'bonus' not in out
