"""Offline HTML and SportCard / MarketGroupings fixtures for one NBA event."""
import copy
import hashlib
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

import pytest

from test_sportsbet_source_capture import book, claw


MATCH = {"game_name": "Boston Celtics at Los Angeles Lakers", "event_id": 123,
         "url": "https://example.invalid/event-123"}
POINTS = {"name": "Player Points", "id": 911}
OU = {"name": "Synthetic Player - Points", "id": 42, "externalId": 420,
      "selections": [
          {"name": "Synthetic Player Over", "id": 11, "externalId": 110, "statusCode": "A",
           "price": {"winPriceNum": 85, "winPriceDen": 100, "handicap": 22.5}},
          {"name": "Synthetic Player Under", "id": 12, "externalId": 120, "statusCode": "A",
           "price": {"winPrice": 1.98}, "handicap": {"display": "+22.5"}}]}
LADDER = {"name": "To Score 20+ Points", "id": 43, "selections": [
    {"name": "Synthetic Player", "id": 15, "price": {"winPrice": 1.55}}]}


def page(with_pair=False):
    data = book()
    data["markets"].pop("m1")
    if with_pair:
        data["markets"]["42"] = {"id": 42, "externalId": 420, "eventId": 123,
                                 "name": OU["name"], "outcomeIds": [11, 12]}
        data["outcomes"]["11"]["externalId"] = 110
        data["outcomes"]["12"]["externalId"] = 120
    else:
        for key in ("11", "12"):
            data["outcomes"].pop(key)
    return data


def run(data, groups, tabs, *, match=MATCH, day=None):
    if isinstance(groups, dict):
        groups = {"statusCode": "A", "bettingStatus": "PRICED", **groups}
    html = "window.__PRELOADED_STATE__ = " + json.dumps({"entities": {"sportsbook": data}}) + ";\n"
    responses = [Mock(text=html)]
    for value in [groups, *tabs]:
        if isinstance(value, (Exception, Mock)):
            responses.append(value)
        else:
            response = Mock()
            response.json.return_value = value
            responses.append(response)
    extractor = claw.SportsbetNBAExtractor(target_date=day)
    with patch.object(extractor.session, "get", side_effect=responses) as get:
        result = extractor.traverse_and_extract([match])["BOS_LAL"]
    return result, [c.args[0] for c in get.call_args_list]


def test_group_only_pair_milestone_and_both_external_ids():
    groups = [POINTS, POINTS, {"name": "Player Points + Assists", "id": 99},
              {"name": "Player Rebounds", "id": 912}, {"name": "Player Assists", "id": 913},
              {"name": "Player Three Point", "id": 914}]
    result, urls = run(page(), {"id": 123, "marketGrouping": groups},
                       [[OU, LADDER], [], {"markets": []}, []])
    assert "/Events/123/SportCard?" in urls[1]
    assert "includeLiveMarketGroupings=false" in urls[1]
    assert [url.split("/Events/")[1] for url in urls[2:]] == [
        f"123/MarketGroupings/{n}/Markets" for n in range(911, 915)]
    assert result["two_way_capture"]["group_api"] == "ok"
    assert result["two_way_capture"]["ou_pairs"] == 1
    assert result["game_lines"] == {"ml_away": "1.7"}
    assert result["player_props"]["points"]["Synthetic Player"]["lines"] == {"20": "1.55", "22.5": "1.85"}
    assert result["player_props_two_way"]["points"]["Synthetic Player"] == {
        "22.5": {"over": "1.85", "under": "1.98"}}
    ids = result["sgm_pricing"]
    assert ids["outcomes"]["points"]["Synthetic Player"] == {
        "22.5": {"market_external_id": 420, "outcome_external_id": 110},
        "20": {"market_external_id": 43, "outcome_external_id": 15}}
    assert ids["outcomes_under"]["points"]["Synthetic Player"] == {
        "22.5": {"market_external_id": 420, "outcome_external_id": 120}}
    receipt = result["research_source_capture"]
    rows = {r["outcome_id"]: r for r in receipt["source_rows"]}
    assert set(rows) == {"11", "12", "13", "15"}
    assert rows["11"]["source_price"] == {"num": 85, "den": 100}
    assert rows["12"]["selection"] == "Under +22.5"
    assert receipt["response_completed_at_utc"] >= result["research_markets"]["captured_at"]
    normalized = {k: result[k] for k in ("game_lines", "player_props", "player_props_two_way")}
    raw = json.dumps(normalized, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    assert receipt["normalized_odds_sha256"] == hashlib.sha256(raw).hexdigest()


def test_group_pair_replaces_complete_or_incomplete_html():
    for missing in (False, True):
        data = page(True)
        if missing:
            data["outcomes"].pop("12")
        result, _ = run(data, {"marketGrouping": [POINTS]}, [[OU, OU, LADDER, LADDER]])
        assert result["two_way_capture"]["ou_pairs"] == 1
        assert result["player_props_two_way"]["points"]["Synthetic Player"]["22.5"] == {
            "over": "1.85", "under": "1.98"}
        receipt = result["research_source_capture"]
        assert len(receipt["source_rows"]) == 4 and not receipt["ambiguous_rows_omitted"]
        assert result["sgm_pricing"]["outcomes_under"]["points"]["Synthetic Player"]["22.5"] == {
            "market_external_id": 420, "outcome_external_id": 120}


@pytest.mark.parametrize("card,tabs", [
    (TimeoutError(), []), ({"id": 999, "marketGrouping": [POINTS]}, []),
    ({"marketGrouping": [POINTS]}, [TimeoutError()]),
    ({"marketGrouping": [POINTS]}, [{"error": 404}]),
])
def test_failed_api_keeps_html(card, tabs):
    result, urls = run(page(True), card, tabs)
    assert len(urls) == 2 + len(tabs)
    assert result["two_way_capture"]["group_api"] == "failed"
    assert result["two_way_capture"]["ou_pairs"] == 1
    assert result["player_props"]["points"]["Synthetic Player"]["lines"] == {"22.5": "1.9"}
    assert len(result["research_source_capture"]["source_rows"]) == 3


def test_partial_tabs_and_no_advertised_tab():
    result, _ = run(page(), {"marketGrouping": [POINTS, {"name": "Player Assists", "id": 912}]},
                    [[OU], TimeoutError()])
    assert result["two_way_capture"]["group_api"] == "partial"
    assert result["two_way_capture"]["ou_pairs"] == 1
    result, urls = run(page(), {"marketGrouping": [{"id": 10, "name": "Top Markets"}]}, [])
    assert result["two_way_capture"]["group_api"] == "no_tabs"
    assert len(urls) == 2 and result["two_way_capture"]["ou_pairs"] == 0


def test_suspended_wrong_event_and_unpriced_selections_never_make_pairs():
    for flag in ({"statusCode": "S"}, {"active": False}, {"displayed": False},
                 {"marketId": 99}, {"eventId": 999}, {"price": {"winPrice": None}}):
        market = copy.deepcopy(OU)
        market["selections"][1].update(flag)
        result, _ = run(page(), {"marketGrouping": [POINTS]}, [[market, LADDER]])
        assert result["two_way_capture"]["ou_pairs"] == 0
        if "price" in flag:
            assert result["two_way_capture"]["group_api"] == "partial"
        assert not result["sgm_pricing"]["outcomes_under"]
        assert result["player_props"]["points"]["Synthetic Player"]["lines"]["20"] == "1.55"
    for flag in ({"statusCode": "S"}, {"eventId": 999}, {"displayed": False}):
        result, _ = run(page(), {"marketGrouping": [POINTS]}, [[dict(OU, **flag)]])
        assert not result["player_props"]["points"]


def test_new_group_reissued_ids_replace_older_suspension():
    reissued = copy.deepcopy(OU)
    for selection in reissued["selections"]:
        selection["id"] += 100
    data = page(True)
    data["outcomes"]["12"]["active"] = False
    result, _ = run(data, {"marketGrouping": [POINTS]}, [[reissued]])
    assert result["player_props_two_way"]["points"]["Synthetic Player"]["22.5"] == {"over": "1.85", "under": "1.98"}
    rows = result["research_source_capture"]["source_rows"]
    assert {r["outcome_id"] for r in rows} == {"111", "112", "13"}


def test_group_fills_missing_pricing_metadata_and_updates_prices():
    data = page(True)
    data["markets"]["42"].pop("externalId")
    data["outcomes"]["12"].pop("externalId")
    result, _ = run(data, {"marketGrouping": [POINTS]}, [[OU]])
    assert result["sgm_pricing"]["outcomes_under"]["points"]["Synthetic Player"]["22.5"] == {
        "market_external_id": 420, "outcome_external_id": 120}
    assert result["player_props_two_way"]["points"]["Synthetic Player"]["22.5"]["under"] == "1.98"


@pytest.mark.parametrize("flag", [
    {"hasBIRStarted": True}, {"bettingStatus": "SUSPENDED"}, {"statusCode": "S"},
    {"isLive": True}, {"isInPlay": True}, {"isClosed": True}, {"isOpen": False},
    {"event": {"id": 123, "hasBIRStarted": True, "bettingStatus": "PRICED", "statusCode": "A"}},
])
def test_unavailable_card_never_fetches_groups(flag):
    result, urls = run(page(True), dict(flag, marketGrouping=[POINTS]), [])
    assert len(urls) == 2 and result["two_way_capture"]["group_api"] == "skipped_live"
    assert result["two_way_capture"]["ou_pairs"] == 1


def test_past_tip_skips_card_and_tab():
    match = dict(MATCH, event_start_time="2000-01-01T10:00:00+11:00")
    result, urls = run(page(), {"marketGrouping": [POINTS]}, [[OU]], match=match)
    assert urls == [match["url"]]
    assert result["two_way_capture"]["group_api"] == "skipped_live"


def test_do_not_accept_response_crossing_tip():
    tip = datetime(2030, 1, 1, tzinfo=timezone.utc)
    before = tip - timedelta(seconds=1)
    with patch.object(claw, "datetime", wraps=datetime) as clock:
        clock.now.side_effect = [before, before, before, tip, tip, tip]
        result, urls = run(page(), {"marketGrouping": [POINTS]}, [[OU]],
                           match=dict(MATCH, event_start_time=tip.isoformat()))
    assert len(urls) == 3
    assert result["two_way_capture"]["group_api"] == "skipped_live"
    assert not result["player_props_two_way"]


@pytest.mark.parametrize("flag", [{"statusCode": "S"}, {"active": False}, {"isOpen": False},
                                  {"isSuspended": True}, {"isClosed": True}, {"inPlay": True}])
def test_unavailable_groups_html_markets_and_rest_legs_do_not_revive(flag):
    result, urls = run(page(), {"marketGrouping": [dict(POINTS, **flag)]}, [])
    assert len(urls) == 2 and result["two_way_capture"]["group_api"] == "no_tabs"
    data = page(True)
    data["markets"]["42"].update(flag)
    result, _ = run(data, {"marketGrouping": [POINTS]}, [[OU]])
    if flag.get("inPlay"):
        assert not result["player_props"]["points"]
    else:
        assert result["player_props_two_way"]
    market = copy.deepcopy(OU)
    market["selections"][1].update(flag)
    result, _ = run(page(), {"marketGrouping": [POINTS]}, [[market]])
    assert not result["player_props_two_way"]


@pytest.mark.parametrize("mid,oid", [(42, 11), (42, 21), (55, 21)])
def test_moved_line_replaces_html_everywhere(mid, oid):
    moved = copy.deepcopy(OU)
    moved.update(id=mid, externalId=550, name="Synthetic Player-Points")
    over, under = moved["selections"]
    over.update(id=oid, externalId=210)
    over["price"]["handicap"] = 23.5
    under.update(id=oid + 1, externalId=220, handicap={"display": "+23.50"})
    result, _ = run(page(True), {"marketGrouping": [POINTS]}, [[moved]])
    assert result["two_way_capture"]["ou_pairs"] == 1
    assert result["player_props_two_way"]["points"]["Synthetic Player"] == {
        "23.5": {"over": "1.85", "under": "1.98"}}
    assert result["player_props"]["points"]["Synthetic Player"]["lines"] == {"23.5": "1.85"}
    for field, external in [("outcomes", 210), ("outcomes_under", 220)]:
        assert result["sgm_pricing"][field]["points"]["Synthetic Player"] == {
            "23.5": {"market_external_id": 550, "outcome_external_id": external}}
    rows = result["research_source_capture"]["source_rows"]
    assert {r["outcome_id"] for r in rows} == {"13", str(oid), str(oid + 1)}
    assert all("22.5" not in r["selection"] for r in rows)


def test_single_legs_from_separate_responses_cannot_form_a_pair():
    data = page(True)
    data["outcomes"].pop("12")
    result, _ = run(data, {"marketGrouping": [POINTS]}, [[dict(OU, selections=OU["selections"][1:])]])
    assert not result["player_props_two_way"]
    assert result["two_way_capture"]["ou_pairs"] == 0


@pytest.mark.parametrize("bad", [None, {}, {"name": "Bad - Points", "selections": []},
                                 {"name": "Bad - Points", "id": 77},
                                 {"name": "Bad - Points", "id": 77, "selections": None}])
def test_malformed_market_does_not_truncate_tab(bad):
    result, _ = run(page(), {"marketGrouping": [None, [], POINTS]}, [[LADDER, bad, OU]])
    assert result["two_way_capture"]["group_api"] == "partial"
    assert result["two_way_capture"]["ou_pairs"] == 1
    assert result["player_props"]["points"]["Synthetic Player"]["lines"]["20"] == "1.55"


def test_malformed_selections_do_not_truncate_market_or_tab():
    over, under = OU["selections"]
    market = dict(OU, selections=[None, over, {"name": "Over"}, dict(under, id=None), {}, under])
    result, _ = run(page(), {"marketGrouping": [POINTS]}, [[market, LADDER]])
    assert result["two_way_capture"]["group_api"] == "partial"
    assert result["two_way_capture"]["ou_pairs"] == 1
    assert result["player_props"]["points"]["Synthetic Player"]["lines"]["20"] == "1.55"


def test_null_fractions_decimal_fallback_and_half_three():
    market = copy.deepcopy(OU)
    market["name"] = "Synthetic Player - Made Threes"
    for selection in market["selections"]:
        selection.update(name=selection["name"] + " +0.50",
                         price={"winPrice": 1.95, "winPriceNum": None, "winPriceDen": None})
        selection.pop("handicap", None)
    result, _ = run(page(), {"marketGrouping": [None, {"name": "Player Three", "id": 914}]}, [[market]])
    assert result["two_way_capture"]["group_api"] == "ok"
    assert result["player_props_two_way"]["threes_made"]["Synthetic Player"] == {
        "0.5": {"over": "1.95", "under": "1.95"}}


def test_http_error_does_not_read_body_or_retry():
    response = Mock()
    response.raise_for_status.side_effect = RuntimeError("HTTP 404")
    result, urls = run(page(True), {"marketGrouping": [POINTS]}, [response])
    assert result["two_way_capture"]["group_api"] == "failed" and len(urls) == 3
    response.json.assert_not_called()


def test_group_output_supports_receipt_sgm_and_availability():
    from nba_daily_auto import nba_featured_availability as availability, nba_market_ledger, nba_source_receipt
    import nba_sgm_quote

    data = page()
    data.update(events={"123": {"externalId": 1, "competitionId": 2}},
                competitions={"2": {"externalId": 2, "classId": 3}}, classes={"3": {"externalId": 3}})
    tip = datetime.now(timezone.utc) + timedelta(days=1)
    day = tip.astimezone(claw.AU_TZ).date().isoformat()
    match = dict(MATCH, event_start_time=tip.isoformat())
    market = copy.deepcopy(OU)
    odds, _ = run(data, {"marketGrouping": [POINTS]}, [[market, LADDER]], match=match, day=day)
    raw = json.dumps(odds).encode()
    now = datetime.now(timezone.utc)
    receipt = nba_source_receipt.inspect(raw, expected_day=day, expected_tag="BOS_LAL", expected_event_id=123,
                                         observed_at=now, official_tip=tip, cutoff_at=tip - timedelta(hours=1))
    assert receipt["status"] == "local_partial" and receipt["matched_prop_sides"] == 3
    legs = [{"player": "Synthetic Player", "market": "pts", "line": line} for line in (22.5, 20)]
    body, status = nba_market_ledger.sgm_price_request(odds, legs)
    assert status == "ok" and body["outcomesExternalIds"] == [
        {"marketExternalId": 420, "outcomeExternalId": 110}, {"marketExternalId": 43, "outcomeExternalId": 15}]
    post = Mock(return_value=(200, {"price": {"numerator": 3, "denominator": 2, "quoteId": "test"}}))
    quote = nba_sgm_quote.quote_combo(odds, legs, post=post, now=now).quote
    assert nba_sgm_quote.quote_valid(quote, odds, legs, now=now)
    pick = dict(legs[0], ou_line=22.5, side="under")
    assert availability.classify(odds, pick) == "open"
    missing = dict(pick, player="Other Player")
    assert availability.classify(odds, missing) == availability.WITHDRAWN
    partial, _ = run(page(True), {"marketGrouping": [POINTS]}, [TimeoutError()])
    assert availability.classify(partial, missing) == "unknown"


def test_milestone_reissued_with_suffix_updates_price_and_adds_other_players():
    data = page()
    data["markets"]["43"] = {"id": 43, "eventId": 123, "name": LADDER["name"], "outcomeIds": [16]}
    data["outcomes"]["16"] = {"name": " Synthetic Player Over +19.50 ", "winPrice": 1.6}
    another = {"name": "Another Player", "id": 17, "price": {"winPrice": 2.1}}
    ladder = dict(LADDER, selections=[*LADDER["selections"], another])
    result, _ = run(data, {"marketGrouping": [POINTS]}, [[ladder]])
    assert result["player_props"]["points"] == {"Synthetic Player": {"lines": {"20": "1.55"}},
                                                "Another Player": {"lines": {"20": "2.1"}}}


def test_invalid_group_id_keeps_valid_tab_and_warns():
    result, urls = run(page(), {"marketGrouping": [{"name": "Player Assists"}, POINTS]}, [[OU]])
    assert len(urls) == 3
    assert result["two_way_capture"]["group_api"] == "partial"
    assert result["two_way_capture"]["ou_pairs"] == 1


def test_audit_started_during_group_fetch_still_produces_snapshot():
    tip = datetime(2030, 1, 1, tzinfo=timezone.utc)
    before = tip - timedelta(seconds=1)
    with patch.object(claw, "datetime", wraps=datetime) as clock:
        clock.now.side_effect = [before, before, before, tip, tip, tip]
        result, urls = run(page(True), {"marketGrouping": [POINTS]}, [[OU]],
                           match={**MATCH, "event_start_time": tip.isoformat()})
    assert len(urls) == 3
    assert result["two_way_capture"]["group_api"] == "skipped_live"
    assert result["player_props_two_way"]
    assert result["captured_at_utc"] == tip.isoformat()


def test_new_group_prices_and_suspended_market_replace_html():
    changed = copy.deepcopy(OU)
    changed['selections'][0]['price'] = {'winPrice': 2.25, 'handicap': 22.5}
    result, _ = run(page(True), {'marketGrouping': [POINTS]}, [[changed]])
    assert result['player_props_two_way']['points']['Synthetic Player']['22.5']['over'] == '2.25'
    result, _ = run(page(True), {'marketGrouping': [POINTS]}, [[dict(OU, statusCode='S')]])
    assert not result['player_props_two_way']
    assert not result['player_props']['points']


def test_one_sided_group_does_not_void_open_pick():
    from nba_daily_auto import nba_featured_availability as availability
    market = copy.deepcopy(OU)
    market['selections'][1]['statusCode'] = 'S'
    other = copy.deepcopy(OU)
    other.update(id=55, name='Other Player - Points')
    for selection in other['selections']:
        selection['id'] += 100
        selection['name'] = selection['name'].replace('Synthetic Player', 'Other Player')
    result, _ = run(page(), {'marketGrouping': [POINTS]}, [[market, other]])
    pick = {'player': 'Synthetic Player', 'market': 'pts', 'ou_line': 22.5, 'side': 'over'}
    assert availability.classify(result, pick) == 'open'
    assert availability.classify(result, dict(pick, side='under')) != 'withdrawn'


def test_api_update_preserves_known_external_ids():
    market = copy.deepcopy(OU)
    market.pop("externalId")
    for selection in market["selections"]:
        selection.pop("externalId")
    result, _ = run(page(True), {"marketGrouping": [POINTS]}, [[market]])
    assert result["sgm_pricing"]["outcomes"]["points"]["Synthetic Player"]["22.5"] == {"market_external_id": 420, "outcome_external_id": 110}


@pytest.mark.parametrize("new_id", [43, 55])
def test_milestone_snapshot_removes_suspended_player_and_replaces_market(new_id):
    data = page()
    data["markets"]["43"] = {"id": 43, "eventId": 123, "name": LADDER["name"], "outcomeIds": [15, 16]}
    data["outcomes"].update({"15": {"name": "Synthetic Player", "winPrice": 1.6}, "16": {"name": "Other Player", "winPrice": 1.7}})
    market = dict(LADDER, id=new_id, selections=[dict(LADDER["selections"][0], statusCode="S"), {"name": "Other Player", "id": 16, "price": {"winPrice": 2.0}}])
    result, _ = run(data, {"marketGrouping": [POINTS]}, [[market]])
    assert result["player_props"]["points"] == {"Other Player": {"lines": {"20": "2.0"}}}


def test_wrong_selection_identity_marks_partial():
    market = copy.deepcopy(OU)
    for selection in market["selections"]:
        selection["marketId"] = 999
    result, _ = run(page(True), {"marketGrouping": [POINTS]}, [[market]])
    assert result["two_way_capture"]["group_api"] == "partial"


@pytest.mark.parametrize("reverse", [False, True])
def test_reissued_open_market_wins_over_old_suspended_market(reverse):
    new = copy.deepcopy(OU)
    new["id"] = 55
    for selection in new["selections"]:
        selection["id"] += 100
    rows = [new, dict(OU, statusCode="S")]
    if reverse:
        rows.reverse()
    result, _ = run(page(True), {"marketGrouping": [POINTS]}, [rows])
    assert result["player_props_two_way"]["points"]["Synthetic Player"]["22.5"]["over"] == "1.85"


def test_milestone_reissued_market_updates_price():
    data = page()
    data["markets"]["43"] = {"id": 43, "eventId": 123, "name": LADDER["name"], "outcomeIds": [15]}
    data["outcomes"]["15"] = {"name": "Synthetic Player", "winPrice": 1.6}
    result, _ = run(data, {"marketGrouping": [POINTS]}, [[dict(LADDER, id=55)]])
    assert result["player_props"]["points"]["Synthetic Player"]["lines"]["20"] == "1.55"


def test_milestone_preserves_external_ids_when_api_omits_them():
    data = page()
    data["markets"]["43"] = {"id": 43, "externalId": 430, "eventId": 123, "name": LADDER["name"], "outcomeIds": [15]}
    data["outcomes"]["15"] = {"name": "Synthetic Player", "externalId": 150, "winPrice": 1.6}
    result, _ = run(data, {"marketGrouping": [POINTS]}, [[LADDER]])
    assert result["sgm_pricing"]["outcomes"]["points"]["Synthetic Player"]["20"] == {"market_external_id": 430, "outcome_external_id": 150}

@pytest.mark.parametrize('flag', ['inPlay', 'isInPlay', 'isLive', 'hasBIRStarted'])
def test_html_live_selection_cannot_be_revived(flag):
    data = page(True)
    data['outcomes']['11'][flag] = True
    result, _ = run(data, {'marketGrouping': [POINTS]}, [[OU]])
    assert not result['player_props_two_way']

@pytest.mark.parametrize('reverse', [False, True])
def test_all_suspended_old_selections_do_not_remove_reissued_market(reverse):
    old = copy.deepcopy(OU)
    for sel in old['selections']:
        sel['isSuspended'] = True
    new = copy.deepcopy(OU)
    new['id'] = 55
    for sel in new['selections']:
        sel['id'] += 100
    rows = [new, old]
    if reverse:
        rows.reverse()
    result, _ = run(page(True), {'marketGrouping': [POINTS]}, [rows])
    assert result['player_props_two_way']['points']['Synthetic Player']['22.5']['over'] == '1.85'


def test_empty_open_market_is_incomplete():
    result, _ = run(page(True), {'marketGrouping': [POINTS]}, [[dict(OU, selections=[])]])
    assert result['two_way_capture']['group_api'] == 'partial'


def test_group_named_half_line_is_canonical_in_receipt():
    market = copy.deepcopy(OU)
    for sel in market['selections']:
        sel['name'] += ' +22.50'
        sel.pop('handicap', None)
    result, _ = run(page(), {'marketGrouping': [POINTS]}, [[market]])
    rows = result['research_source_capture']['source_rows']
    assert {r['selection'] for r in rows if r['outcome_id'] in ('11', '12')} == {'Over +22.5', 'Under +22.5'}


def test_suspended_old_id_does_not_delete_new_html_market():
    data = page(True)
    data['markets']['55'] = data['markets'].pop('42')
    data['markets']['55']['id'] = 55
    new = dict(OU, id=55)
    result, _ = run(data, {'marketGrouping': [POINTS]}, [[dict(OU, statusCode='S'), new]])
    assert result['two_way_capture']['group_api'] == 'ok'
    assert result['player_props_two_way']['points']['Synthetic Player']['22.5']['over'] == '1.85'


def test_two_same_name_suspended_html_markets_are_removed():
    data = page(True)
    data['markets']['55'] = dict(data['markets']['42'], id=55, outcomeIds=[111, 112])
    data['outcomes']['111'] = dict(data['outcomes']['11'])
    data['outcomes']['112'] = dict(data['outcomes']['12'])
    result, _ = run(data, {'marketGrouping': [POINTS]}, [[dict(OU, statusCode='S'), dict(OU, id=55, statusCode='S')]])
    assert not result['player_props_two_way']

@pytest.mark.parametrize('label', ['Synthetic Player Under +19.5', 'Synthetic Player Over +18.5'])
def test_contradictory_milestone_is_not_used(label):
    market = copy.deepcopy(LADDER)
    market['selections'][0]['name'] = label
    result, _ = run(page(), {'marketGrouping': [POINTS]}, [[market]])
    assert result['two_way_capture']['group_api'] == 'partial'
    assert not result['player_props']['points']


def test_empty_open_market_never_marks_pick_withdrawn_on_refresh():
    from nba_daily_auto import nba_featured_availability as availability
    other = copy.deepcopy(OU)
    other.update(id=55, name='Other Player - Points')
    for selection in other['selections']:
        selection['id'] += 100
    pick = {'player': 'Synthetic Player', 'market': 'pts', 'ou_line': 22.5, 'side': 'over'}
    missing, _ = run(page(), {'marketGrouping': [POINTS]}, [[dict(OU, selections=[]), other]])
    restored, _ = run(page(), {'marketGrouping': [POINTS]}, [[OU, other]])
    assert availability.classify(missing, pick) == 'unknown'
    assert availability.classify(restored, pick) == 'open'


def test_matching_milestone_suffix_is_accepted():
    market = copy.deepcopy(LADDER)
    market['selections'][0]['name'] = 'Synthetic Player Over +19.5'
    result, _ = run(page(), {'marketGrouping': [POINTS]}, [[market]])
    assert result['two_way_capture']['group_api'] == 'ok'
    assert result['player_props']['points']['Synthetic Player']['lines']['20'] == '1.55'
