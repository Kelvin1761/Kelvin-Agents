"""Pure synthetic input; no network, clock access, files or production data."""
import copy
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import nba_source_receipt as receipt
from test_sportsbet_source_capture import book, capture, claw

CAP = datetime(2026, 12, 19, 1, tzinfo=timezone.utc)
OBS, CUT, TIP = CAP + timedelta(seconds=4), CAP + timedelta(minutes=3), CAP + timedelta(hours=1)


def payload():
    extractor = claw.SportsbetNBAExtractor()
    odds, source = capture(extractor, book(), at=CAP.isoformat())
    odds.update(source='Sportsbet_Extractor', target_analysis_date='2026-12-19',
                sportsbet_event_id=123, event_start_time=TIP.isoformat(), research_source_capture=source)
    return odds


def call(value, *, day='2026-12-19', tag='BOS_LAL', event=123, observed=OBS, tip=TIP, cutoff=CUT):
    raw = json.dumps(value, allow_nan=True).encode() if not isinstance(value, bytes) else value
    return receipt.inspect(raw, expected_day=day, expected_tag=tag, expected_event_id=event,
                           observed_at=observed, official_tip=tip, cutoff_at=cutoff)


def test_eligible_source_rows_are_local_partial_not_independent():
    result = call(payload())
    assert result['status'] == 'local_partial' and result['independent_time_proven'] is False
    assert result['matched_prop_sides'] == 2 and result['unsupported_rows'] == 1
    assert result['observed_at_utc'] == OBS.isoformat()
    assert len(result['receipt_sha256']) == 64
    encoded = json.dumps(result)
    assert all(s not in encoded for s in ('Synthetic Player', 'outcome', '22.5', '1.9'))


@pytest.mark.parametrize('mode', ['wrong_source', 'wrong_day', 'wrong_tag', 'wrong_event', 'missing_source',
                                 'bad_capture_event', 'naive_time', 'capture_after_observed', 'late_observed',
                                 'cutoff_at_tip', 'book_tip_before_cutoff', 'corrupt_odds'])
def test_event_and_time_fail_closed(mode):
    row = payload(); args = {}
    if mode == 'wrong_source': row['source'] = 'other'
    if mode == 'wrong_day': args['day'] = '2026-12-18'
    if mode == 'wrong_tag': args['tag'] = 'LAL_BOS'
    if mode == 'wrong_event': args['event'] = 999
    if mode == 'missing_source': row.pop('research_source_capture')
    if mode == 'bad_capture_event': row['research_source_capture']['event_id'] = '999'
    if mode == 'naive_time': args['observed'] = OBS.replace(tzinfo=None)
    if mode == 'capture_after_observed': args['observed'] = CAP - timedelta(seconds=1)
    if mode == 'late_observed': args['observed'] = CUT
    if mode == 'cutoff_at_tip': args['cutoff'] = TIP
    if mode == 'book_tip_before_cutoff': row['event_start_time'] = CUT.isoformat()
    if mode == 'corrupt_odds': row['player_props']['points']['Synthetic Player']['lines']['22.5'] = '5.0'
    assert call(row, **args)['status'] == 'unverified'


@pytest.mark.parametrize('mode', ['source_price', 'normalized_price', 'duplicate_source', 'same_outcome_other_market',
                                 'source_version', 'raw_json_duplicate', 'invalid_nans'])
def test_tamper_and_ambiguity_fail_closed(mode):
    odds = payload(); source = odds['research_source_capture']; row = source['source_rows'][0]
    if mode == 'source_price': row['source_price'] = 5.0
    if mode == 'normalized_price': row['normalized_price'] = '8.0'
    if mode == 'duplicate_source': source['source_rows'].append(copy.deepcopy(row))
    if mode == 'same_outcome_other_market':
        dup = copy.deepcopy(row); dup['market_id'] = 'other'; dup['market'] = 'Different'; source['source_rows'].append(dup)
    if mode == 'source_version': source['version'] = 2
    if mode == 'raw_json_duplicate': odds = b'{"source":"x","source":"y"}'
    if mode == 'invalid_nans': row['source_price'] = float('nan')
    assert call(odds)['status'] == 'unverified'


def test_normalized_values_must_match_source_even_after_hash_recomputed():
    odds = payload(); odds['player_props']['points']['Synthetic Player']['lines']['22.5'] = '9.0'
    normalized = {k: odds.get(k) for k in ('game_lines', 'player_props', 'player_props_two_way')}
    odds['research_source_capture']['normalized_odds_sha256'] = receipt.sha256(receipt._encoded(normalized)).hexdigest()
    assert call(odds)['status'] == 'unverified'


def test_tip_conflict_and_sydney_day_are_not_guessed():
    row = payload(); row['event_start_time'] = (TIP + timedelta(minutes=1)).isoformat()
    assert call(row)['reason'] == 'tip_conflict'
    assert call(payload(), day='2026-12-18')['status'] == 'unverified'


def test_response_capture_at_cutoff_is_not_pregame_evidence():
    row = payload(); row['research_source_capture']['response_completed_at_utc'] = CUT.isoformat()
    assert call(row, observed=CUT + timedelta(seconds=1), cutoff=CUT + timedelta(seconds=2))['status'] == 'local_partial'
    assert call(row, observed=CUT, cutoff=CUT)['status'] == 'unverified'


def test_repeated_normalized_leg_from_different_source_is_rejected():
    odds = payload(); rows = odds['research_source_capture']['source_rows']
    source = next(r for r in rows if r['outcome_id'] == '11')
    alias = copy.deepcopy(source); alias.update(market_id='different', outcome_id='new',
                                               market='Synthetic Player - Points', selection='Over 22.5')
    rows.append(alias)
    assert call(odds)['status'] == 'unverified'


def test_invalid_output_never_includes_exception_or_input_data():
    outcome = call(b'{bad')
    assert outcome == {'version': receipt.SCHEMA, 'status': 'unverified', 'reason': 'invalid_or_mismatch',
                       'independent_time_proven': False}


@pytest.mark.parametrize("selection", [
    "Over Under +22.5", "Under Over +22.5", "Over 22.5 23.5", "Over 22.50", "Over -22.5",
    "Not Over 22.5", "Under 22.5 pts", "Over 22.5 / Under 23.5"])
def test_player_ou_requires_one_direction_and_one_half_line(selection):
    row = dict(market="Synthetic Player - Points", selection=selection, normalized_price="1.9")
    assert receipt._map_prop(row, payload()) is None


@pytest.mark.parametrize("selection,accepted", [
    ("Jean-Paul Test", True), ("Jean-Paul Test Over", True), ("Jean-Paul Test Over +4.5", True),
    ("Jean-Paul Test Under", False), ("Jean-Paul Test Under 4.5", False),
    ("Jean-Paul Test Over +5.5", False), ("Jean-Paul Test 4.5", False),
    ("Jean-Paul Test Over 4.5 5.5", False), ("Jean-Paul Test Under Over +4.5", False)])
def test_milestones_cannot_turn_an_under_or_wrong_line_into_an_over(selection, accepted):
    row = dict(market="To Score 5+ Points", selection=selection, normalized_price="1.9")
    odds = {"player_props":{"points":{"Jean-Paul Test":{"lines":{"5":"1.9"}}}}}
    assert receipt._map_prop(row, odds) == (("points","Jean-Paul Test","5","over") if accepted else None)
