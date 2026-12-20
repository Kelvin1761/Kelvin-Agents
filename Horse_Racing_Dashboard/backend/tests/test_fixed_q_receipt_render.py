"""Synthetic receipt-to-dashboard boundary; no market access or user data."""
import copy
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
for path in (ROOT / 'Horse_Racing_Dashboard/backend', ROOT / '.agents/skills/au_racing',
             ROOT / '.agents/skills/shared_racing/scripts'):
    sys.path.insert(0, str(path))

import sb_exotic_price as sb
from sb_http_fetch import fixed_win_source
from services import au_exotic_display as display, ticket_display as tickets


@pytest.fixture
def sample(tmp_path, monkeypatch):
    now = datetime(2026, 12, 19, 3, tzinfo=timezone.utc)
    start = now + timedelta(minutes=30)
    names = ['Alpha', 'Beta', 'Gamma', 'Delta']
    event = {'id': 123, 'raceNumber': 2, 'startTime': int(start.timestamp()), 'externalId': 'event-1',
             'markets': [{'name': 'Win or Place', 'statusCode': 'A', 'selections': [
                 {'runnerNumber': i, 'name': name, 'statusCode': 'A',
                  'prices': [{'priceCode': 'L', 'winPrice': 2. + i}]} for i, name in enumerate(names, 1)]}],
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
    rows = [{**quote, 'combo': [1, 2]}, {**quote, 'combo': [1, 3], 'quotation_id': 'quote-2', 'price': 7}]
    shadow = {'status': 'ok', 'sealed_at': now.isoformat(), 'race_start': start.isoformat(),
              'runners': [{'no': i, 'name': name} for i, name in enumerate(names, 1)],
              'Q': rows, 'Duet': [], 'Trifecta': [], 'fixed_q_evidence': evidence}
    field = {i: {'horse_name': name} for i, name in enumerate(names, 1)}
    race = {'race_number': 2, 'horses': [{'horse_number': i, **horse} for i, horse in field.items()]}
    dist = {'Q': {(1, 2): .4, (1, 3): .3, (2, 3): .2},
            'QP': {(1, 2): .7, (1, 3): .5, (2, 3): .3},
            'Trifecta': {(1, 2, 3): .2, (1, 3, 2): .1, (2, 1, 3): .05}}
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now
    monkeypatch.setattr(display, 'datetime', Clock)
    folder = tmp_path / '2026-12-19 Test'
    folder.mkdir()
    meta = {'date': '2026-12-19', 'venue': 'Test'}
    return {'now': now, 'start': start, 'folder': folder, 'shadow': shadow, 'race': race,
            'field': field, 'dist': dist, 'meta': meta}


def attach(s):
    display.attach_au_exotic(s['race'], s['folder'], 2, board={'races': {'2': s['shadow']}})


def render(s, *, now=None, meta=None, start=None):
    return tickets._attach_prices(s['race'], s['field'], s['dist'], start or s['start'], 'au', None,
                                   meta=s['meta'] if meta is None else meta, now=now or s['now'])


def status(output):
    return output.get('fixed_q_evidence', {}).get('status', 'unverified')


def test_valid_receipt_only_certifies_exact_pair_and_hides_private_book(sample):
    attach(sample)
    payload = sample['race']['au_exotic_shadow']
    out = render(sample)
    assert status(out) == 'verified'
    assert out['fixed_q_evidence']['numbers'] == [1, 2]
    assert out['fixed_q_evidence']['numbers'] != [1, 3]
    priced = [r['numbers'] for r in out['pools']['Q']['rows'] if 'ev' in r]
    assert priced == [[1, 2]]
    encoded = json.dumps({'payload': payload, 'preview': out})
    for private in ('fixed_q_evidence": {"source', 'outcomesExternalIds', 'market-1', 'outcome-1', 'winPrice'):
        assert private not in encoded
    assert all('price' not in row for row in out['pools']['QP']['rows'])


@pytest.mark.parametrize('delta', [-1, 61])
def test_receipt_future_or_old_at_render_is_never_verified(sample, delta):
    attach(sample)
    view = render(sample, now=sample['now'] + timedelta(seconds=delta))
    assert status(view) != 'verified'
    assert all('price' not in r and 'ev' not in r for r in view['pools']['Q']['rows'])
    assert 'bonus' not in view


@pytest.mark.parametrize('changed', ['date', 'venue', 'start', 'race'])
def test_cached_receipt_metadata_must_still_match(sample, changed):
    attach(sample)
    assert status(render(sample)) == 'verified'
    meta, start = dict(sample['meta']), sample['start']
    if changed == 'date': meta['date'] = '2026-12-20'
    if changed == 'venue': meta['venue'] = 'Elsewhere'
    if changed == 'start': start += timedelta(minutes=1)
    if changed == 'race': sample['race']['race_number'] = 3
    assert status(render(sample, meta=meta, start=start)) != 'verified'


@pytest.mark.parametrize('mode', ['replacement', 'duplicate_name'])
def test_current_roster_change_cannot_validate(sample, mode):
    if mode == 'replacement': sample['race']['horses'][0]['horse_name'] = 'Different'
    else: sample['race']['horses'][1]['horse_name'] = 'Alpha'
    attach(sample)
    assert sample['race']['au_exotic_shadow']['fixed_q_status']['status'] != 'verified'


@pytest.mark.parametrize('change', ['id', 'price', 'pair', 'market'])
def test_changed_cached_quote_or_market_cannot_keep_verified_label(sample, change):
    attach(sample)
    assert status(render(sample)) == 'verified'
    shadow = sample['race']['au_exotic_shadow']
    if change == 'id': shadow['Q'][0]['quotation_id'] = 'different'
    if change == 'price': shadow['Q'][0]['price'] = 500
    if change == 'pair': shadow['Q'][0]['combo'] = [1, 4]
    if change == 'market':
        shadow['Duet'].append(shadow['Q'].pop(0))
    assert status(render(sample)) != 'verified'


def test_legacy_or_missing_evidence_is_not_verified(sample):
    sample['shadow']['fixed_q_evidence']['version'] = 1
    attach(sample)
    assert status(render(sample)) == 'unverified'
    sample['shadow'].pop('fixed_q_evidence')
    attach(sample)
    assert status(render(sample)) == 'unverified'


@pytest.mark.parametrize('change', ['id', 'price', 'pair', 'market'])
def test_changed_board_quote_before_attach_is_unverified(sample, change):
    row = sample['shadow']['Q'][0]
    if change == 'id': row['quotation_id'] = 'different'
    if change == 'price': row['price'] = 500
    if change == 'pair': row['combo'] = [1, 4]
    if change == 'market': sample['shadow']['Duet'].append(sample['shadow']['Q'].pop(0))
    attach(sample)
    assert status(render(sample)) != 'verified'


def test_same_numbers_new_current_horse_invalidates_cache(sample):
    attach(sample)
    assert status(render(sample)) == 'verified'
    sample['field'][1]['horse_name'] = 'A Replacement'
    assert status(render(sample)) != 'verified'


def test_duplicate_q_rows_cannot_be_verified(sample):
    sample['shadow']['Q'].append(copy.deepcopy(sample['shadow']['Q'][0]))
    attach(sample)
    assert status(render(sample)) != 'verified'


@pytest.mark.parametrize('mutation', ['crossed_market', 'event_id', 'binding'])
def test_crossed_external_request_rejected_even_with_valid_checksum(sample, mutation):
    import hashlib
    evidence = sample['shadow']['fixed_q_evidence']
    if mutation == 'crossed_market':
        evidence['request']['outcomesExternalIds'][0]['marketExternalId'] = 'other-market'
    elif mutation == 'event_id':
        evidence['request']['eventExternalId'] = 'other-event'
    else:
        evidence['bindings'][0]['number'] = 2
    content = {key: value for key, value in evidence.items() if key != 'sha256'}
    evidence['sha256'] = hashlib.sha256(json.dumps(content, ensure_ascii=False, sort_keys=True,
                                                  separators=(',', ':'), allow_nan=False).encode()).hexdigest()
    attach(sample)
    assert status(render(sample)) != 'verified'


@pytest.mark.parametrize("venue,day", [("Bunbury", "2026-12-19"), ("Randwick", "2026-12-20")])
def test_start_uses_track_local_date_even_across_midnight(venue, day):
    at = datetime(2026, 12, 19, 14, 30, tzinfo=timezone.utc)
    race = {"start_time": at.timestamp()}
    assert tickets._start(race, day, "au", venue) == at
    with pytest.raises(ValueError, match="meeting day"):
        tickets._start(race, day, "au", "Unlisted")
    with pytest.raises(ValueError, match="meeting day"):
        tickets._start(race, day.replace("19", "20") if day.endswith("19") else "2026-12-19", "au", venue)


@pytest.mark.parametrize("pool", ["Exacta", "First4", "QP", "Duet", "Trifecta"])
def test_cross_pool_reuse_invalidates_both_displays(sample, pool):
    attach(sample)
    shadow = sample["race"]["au_exotic_shadow"]
    shadow.setdefault(pool, []).append(copy.deepcopy(shadow["Q"][0]))
    out = render(sample)
    assert status(out) == "invalid"
    assert shadow["fixed_q_status"] == {"status": "invalid"}
    assert "bonus" not in out
    assert not any("price" in row for row in out["pools"]["Q"]["rows"])


def test_rescheduled_current_race_drops_the_old_archive_as_well_as_prices(sample):
    attach(sample)
    out = render(sample, start=sample['start'] + timedelta(minutes=1))
    assert out.get('notice') == 'changed' and 'bonus' not in out
    assert 'au_exotic_shadow' not in sample['race']
