"""Check direct adjacent diagnostics bind one unambiguous Q row."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / '.agents/skills/au_racing'),
                str(ROOT / '.agents/skills/shared_racing/scripts')]
import sb_exotic_price as sb
from sb_http_fetch import fixed_win_source
from fixed_q_diagnostic import audit_adjacent_quote


def sample():
    now = datetime(2026, 12, 19, 3, tzinfo=timezone.utc)
    start = now + timedelta(minutes=30)
    names = ['Alpha', 'Beta', 'Gamma', 'Delta']
    event = {'id': 123, 'raceNumber': 2, 'startTime': int(start.timestamp()), 'externalId': 'event-1',
             'markets': [{'name': 'Win or Place', 'statusCode': 'A', 'selections': [
                 {'runnerNumber': i, 'name': name, 'statusCode': 'A',
                  'prices': [{'priceCode': 'L', 'winPrice': 2. + i / 2}]} for i, name in enumerate(names, 1)]}],
             'srmExoticsMarketList': [{'name': 'Top 2', 'externalId': 'market-1', 'selections': [
                 {'name': name, 'externalId': f'outcome-{i}'} for i, name in enumerate(names, 1)]}]}
    card = {'racecardEvent': event}
    card['_fixed_win_source'] = fixed_win_source(event, '2026-12-19', 'Test', 123, 2, now.isoformat())
    quoter = sb.Quoter(card, clock=lambda: now, start=start,
                       request=lambda *_: {'price': {'quotationId': 'quote-1',
                                                      'minimumPrice': {'numerator': 4, 'denominator': 1}}})
    quote, reason = quoter.quote('Q', [1, 2])
    assert not reason
    evidence = sb.fixed_q_evidence(card, [1, 2], quote, sealed=now, start=start,
                                   request_body=quoter.last_request)
    row = {**quote, 'combo': [1, 2]}
    race = {'status': 'ok', 'sealed_at': now.isoformat(), 'race_start': start.isoformat(),
            'runners': [{'no': i, 'name': name} for i, name in enumerate(names, 1)],
            'Q': [row], 'fixed_q_evidence': evidence}
    return race, row


def test_direct_audit_rejects_duplicate_pair_or_reused_quote_id():
    race, row = sample()
    def audit(candidate=row):
        return audit_adjacent_quote(race, candidate, day='2026-12-19', venue='Test', race_number=2)
    assert audit()['diagnostic_only'] is True
    race['Q'].append(dict(row))
    with pytest.raises(ValueError):
        audit()
    race['Q'][-1] = {**row, 'combo': [1, 3]}
    with pytest.raises(ValueError):
        audit()
    race['Q'].pop()
    with pytest.raises(ValueError):
        audit({**row, 'price': row['price'] + 1})


def test_validate_checks_own_row_binding_status_and_scratches():
    import copy
    from fixed_q_evidence import validate, _digest
    race, row = sample()
    ev = race['fixed_q_evidence']
    def check(r=race, e=ev, q=row):
        return validate(e, r, q, day='2026-12-19', venue='Test', race_number=2)
    assert check()
    for key in ('Q', 'Exacta'):
        r = copy.deepcopy(race)
        r[key].append(dict(row)) if key == 'Q' else r.update(Exacta=[dict(row)])
        with pytest.raises(ValueError):check(r=r)
    for status in ('unavailable', 'error', None):
        r = copy.deepcopy(race); r['status'] = status
        with pytest.raises(ValueError):check(r=r)
    r = copy.deepcopy(race); r['scratched'] = [1]
    with pytest.raises(ValueError):check(r=r)
    for field, value in [('statusCode','S'), ('statusCode',None), ('isOpen',False), ('isSuspended',True)]:
        e=copy.deepcopy(ev); market=e['source']['event']['markets'][0]; market[field]=value
        e['source']['event_sha256']=_digest(e['source']['event'])
        e['sha256']=_digest({k:v for k,v in e.items() if k!='sha256'})
        with pytest.raises(ValueError):check(e=e)
    e=copy.deepcopy(ev); del e['source']['event']['markets'][0]['statusCode']
    e['source']['event_sha256']=_digest(e['source']['event'])
    e['sha256']=_digest({k:v for k,v in e.items() if k!='sha256'})
    with pytest.raises(ValueError,match='status unknown'):check(e=e)


def test_legacy_coverage_underround_is_counted_and_minute_clock_rejected(tmp_path, monkeypatch):
    import json
    import fixed_q_diagnostic as d
    with pytest.raises(ValueError): d._at('2026-12-19T03:00+00:00')
    folder=tmp_path/'2026-12-19 Test Race 1-1'; folder.mkdir()
    (folder/'AU_Exotic_Shadow.json').write_text(json.dumps({'races':{'1':{'status':'ok','Q':[{'price':5}]}}}))
    def fail(*args):raise d.devig.UnderroundError('synthetic')
    monkeypatch.setattr(d,'audit_quote',fail)
    result=d.price_coverage(tmp_path,day='2026-12-19')
    assert result['excluded']['underround']==1


def test_duplicate_win_markets_and_suspended_event_cannot_verify():
    import copy
    from fixed_q_evidence import _digest, validate
    race,row=sample(); original=race['fixed_q_evidence']
    for change in ('extra_market','event_closed'):
        e=copy.deepcopy(original); event=e['source']['event']
        if change == 'extra_market':event['markets'].append(copy.deepcopy(event['markets'][0]))
        else:event['statusCode']='S'
        e['source']['event_sha256']=_digest(event)
        e['sha256']=_digest({k:v for k,v in e.items() if k!='sha256'})
        with pytest.raises(ValueError):
            validate(e,race,row,day='2026-12-19',venue='Test',race_number=2)


@pytest.mark.parametrize('level,key,value', [
    ('event', 'isOpen', False), ('event', 'isClosed', True),
    ('selection', 'isOpen', False), ('selection', 'isClosed', True),
    ('selection', 'isSuspended', True), ('selection', 'status', 'CLOSED'),
])
def test_explicit_closed_flags_survive_projection_and_reject(level, key, value):
    from fixed_q_evidence import _digest, validate
    race, row = sample()
    evidence = race['fixed_q_evidence']
    event = evidence['source']['event']
    target = event if level == 'event' else event['markets'][0]['selections'][0]
    target[key] = value
    projected = fixed_win_source(event, '2026-12-19', 'Test', 123, 2,
                                 evidence['source']['captured_at'])
    assert (projected['event'] if level == 'event' else
            projected['event']['markets'][0]['selections'][0])[key] is value
    evidence['source'] = projected
    evidence['sha256'] = _digest({k: v for k, v in evidence.items() if k != 'sha256'})
    with pytest.raises(ValueError):
        validate(evidence, race, row, day='2026-12-19', venue='Test', race_number=2)


@pytest.mark.parametrize('pool', ['Q', 'Duet', 'QP', 'Exacta', 'Trifecta', 'First4'])
def test_any_pool_key_requires_unique_q_binding(pool):
    import copy
    from fixed_q_evidence import validate
    race,row=sample(); evidence=race['fixed_q_evidence']
    race.pop('Q')
    # A completely unpooled, independently supplied row remains supported.
    assert validate(evidence,race,row,day='2026-12-19',venue='Test',race_number=2)
    race[pool]=[]
    with pytest.raises(ValueError):validate(evidence,race,row,day='2026-12-19',venue='Test',race_number=2)
    race['Q']=[row]
    if pool != 'Q':
        race[pool]=[copy.deepcopy(row)]
        with pytest.raises(ValueError):validate(evidence,race,row,day='2026-12-19',venue='Test',race_number=2)


@pytest.mark.parametrize('pool', ['Q', 'Duet', 'QP', 'Exacta', 'Trifecta', 'First4'])
@pytest.mark.parametrize('bad', [None, {}, '', 0, False, [None]])
def test_present_pool_must_be_list_of_objects(pool, bad):
    from fixed_q_evidence import validate
    race,row=sample(); race[pool]=bad
    if bad is None and pool != 'Q':
        assert validate(race['fixed_q_evidence'],race,row,day='2026-12-19',venue='Test',race_number=2)
        return
    with pytest.raises(ValueError):
        validate(race['fixed_q_evidence'],race,row,day='2026-12-19',venue='Test',race_number=2)


def test_numeric_equivalence_does_not_bypass_exact_row_or_protocol_types():
    import copy
    from fixed_q_evidence import validate, _digest
    race,row=sample(); evidence=race['fixed_q_evidence']
    def check(ev=evidence, r=row, **kw):
        return validate(ev,race,r,day='2026-12-19',venue='Test',race_number=2,**kw)
    as_integer=dict(row,price=int(row['price']))
    assert as_integer == row
    with pytest.raises(ValueError,match='binding mismatch'):check(r=as_integer)
    for key, value in [('version',2.0), ('classId',True), ('classId',1.0)]:
        bad=copy.deepcopy(evidence)
        if key=='version':bad['version']=value
        else:bad['request']['classId']=value
        bad['sha256']=_digest({k:v for k,v in bad.items() if k!='sha256'})
        with pytest.raises(ValueError):check(ev=bad)
    for age in (True,float('nan'),float('inf')):
        with pytest.raises(ValueError):check(max_age_seconds=age)
    for value in (True,1.0):
        bad=copy.deepcopy(evidence); bad['combo'][0]=value
        bad['sha256']=_digest({k:v for k,v in bad.items() if k!='sha256'})
        with pytest.raises(ValueError):check(ev=bad)
