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
             'markets': [{'name': 'Win or Place', 'selections': [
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
