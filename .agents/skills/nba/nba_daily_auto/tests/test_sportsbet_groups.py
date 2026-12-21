"""Offline HTML and SportCard / MarketGroupings fixtures for one NBA event."""
import copy
import hashlib
import json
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


def run(data, groups, tabs):
    html = "window.__PRELOADED_STATE__ = " + json.dumps({"entities": {"sportsbook": data}}) + ";\n"
    responses = [Mock(text=html)]
    for value in [groups, *tabs]:
        if isinstance(value, Exception):
            responses.append(value)
        else:
            response = Mock()
            response.json.return_value = value
            responses.append(response)
    extractor = claw.SportsbetNBAExtractor()
    with patch.object(extractor.session, "get", side_effect=responses) as get:
        result = extractor.traverse_and_extract([MATCH])["BOS_LAL"]
    return result, [c.args[0] for c in get.call_args_list]


def test_group_only_pair_milestone_and_both_external_ids():
    groups = [POINTS, POINTS, {"name": "Player Points + Assists", "id": 99},
              {"name": "Player Rebounds", "id": 912}, {"name": "Player Assists", "id": 913},
              {"name": "Player Three Point", "id": 914}]
    result, urls = run(page(), {"id": 123, "marketGrouping": groups},
                       [[OU, LADDER], [], {"markets": []}, []])
    assert "/Events/123/SportCard?" in urls[1]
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
    assert rows["12"]["selection"] == "Synthetic Player Under +22.5"
    assert receipt["response_completed_at_utc"] >= result["research_markets"]["captured_at"]
    normalized = {k: result[k] for k in ("game_lines", "player_props", "player_props_two_way")}
    raw = json.dumps(normalized, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    assert receipt["normalized_odds_sha256"] == hashlib.sha256(raw).hexdigest()


def test_html_wins_duplicates_but_missing_side_can_be_filled():
    for missing in (False, True):
        data = page(True)
        if missing:
            data["outcomes"].pop("12")
        result, _ = run(data, {"marketGrouping": [POINTS]}, [[OU, OU, LADDER, LADDER]])
        assert result["two_way_capture"]["ou_pairs"] == 1
        assert result["player_props_two_way"]["points"]["Synthetic Player"]["22.5"] == {
            "over": "1.9", "under": "1.98" if missing else "2.0"}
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
    result, _ = run(page(True), card, tabs)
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
    assert len(urls) == 2 and result["two_way_capture"]["ou_pairs"] == 0


def test_suspended_wrong_event_and_unpriced_selections_never_make_pairs():
    for flag in ({"statusCode": "S"}, {"active": False}, {"displayed": False},
                 {"marketId": 99}, {"eventId": 999}, {"price": {"winPrice": None}}):
        market = copy.deepcopy(OU)
        market["selections"][1].update(flag)
        result, _ = run(page(), {"marketGrouping": [POINTS]}, [[market, LADDER]])
        assert result["two_way_capture"]["ou_pairs"] == 0
        assert not result["sgm_pricing"]["outcomes_under"]
        assert result["player_props"]["points"]["Synthetic Player"]["lines"]["20"] == "1.55"
    for flag in ({"statusCode": "S"}, {"eventId": 999}, {"displayed": False}):
        result, _ = run(page(), {"marketGrouping": [POINTS]}, [[dict(OU, **flag)]])
        assert not result["player_props"]["points"]


def test_reissued_ids_cannot_replace_duplicate_html_leg_or_revive_suspension():
    reissued = copy.deepcopy(OU)
    for selection in reissued["selections"]:
        selection["id"] += 100
    data = page(True)
    data["outcomes"]["12"]["active"] = False
    result, _ = run(data, {"marketGrouping": [POINTS]}, [[reissued]])
    assert not result["player_props_two_way"]
    assert result["player_props"]["points"]["Synthetic Player"]["lines"] == {"22.5": "1.9"}
    rows = result["research_source_capture"]["source_rows"]
    assert {r["outcome_id"] for r in rows} == {"11", "13"}


def test_group_fills_missing_pricing_metadata_and_preserves_html_prices():
    data = page(True)
    data["markets"]["42"].pop("externalId")
    data["outcomes"]["12"].pop("externalId")
    result, _ = run(data, {"marketGrouping": [POINTS]}, [[OU]])
    assert result["sgm_pricing"]["outcomes_under"]["points"]["Synthetic Player"]["22.5"] == {
        "market_external_id": 420, "outcome_external_id": 120}
    assert result["player_props_two_way"]["points"]["Synthetic Player"]["22.5"]["under"] == "2.0"
