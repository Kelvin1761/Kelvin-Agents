"""Availability refresh is verified and atomic; no live network or data writes."""
from __future__ import annotations

import copy
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import pytest

NBA = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(NBA))
sys.path.insert(0, str(NBA / "nba_data_extractor" / "scripts"))
import nba_availability as a
import nba_extractor as extractor

NOW = datetime(2026, 10, 23, 0, tzinfo=timezone.utc)
NAMES = [f"Fixture Player{i}" for i in range(5)]


def maps(captured=NOW, status="Out"):
    return {team: a.InjuryMap({NAMES[0]: status}, [a.player_name_key(n) for n in NAMES], captured.isoformat())
            for team in ("BOS", "LAL")}


def package(captured=NOW):
    base = {"meta": {"date": (NOW + timedelta(hours=2)).isoformat(),
                     "away": {"abbr": "BOS"}, "home": {"abbr": "LAL"}},
            "players": {t: [{"name": NAMES[0], "gamelog": {"PTS": [10]}}] for t in ("BOS", "LAL")},
            "team_stats": {"BOS": {"PACE": 99}}}
    return a.apply_availability(base, maps(captured))


class Response:
    status_code = 200

    def __init__(self, athletes):
        self.athletes = athletes

    def json(self):
        return {"athletes": self.athletes}


def test_verified_empty_injury_list_is_healthy_and_aliases_are_supported():
    get = mock.Mock(return_value=Response([{"fullName": n, "injuries": []} for n in NAMES]))
    result = a.fetch_team_availability("GSW", get=get, now=NOW)
    assert isinstance(result, a.InjuryMap) and result == {}
    assert len(result.roster_names) == 5
    assert "/GS/roster" in get.call_args.args[0]


@pytest.mark.parametrize("athletes", [None, [], [{"fullName": n} for n in NAMES[:4]],
                                        [{"fullName": "Same Name"}] * 5,
                                        [{"fullName": n, "injuries": [{}]} for n in NAMES]])
def test_incomplete_roster_is_not_a_healthy_response(athletes):
    with pytest.raises(a.AvailabilityUnavailable):
        a.fetch_team_availability("BOS", get=lambda *args, **kwargs: Response(athletes), now=NOW)


def test_network_or_http_failure_is_not_healthy():
    with pytest.raises(a.AvailabilityUnavailable):
        a.fetch_team_availability("BOS", get=mock.Mock(side_effect=TimeoutError))
    response = Response([])
    response.status_code = 503
    with pytest.raises(a.AvailabilityUnavailable, match="HTTP 503"):
        a.fetch_team_availability("BOS", get=lambda *args, **kwargs: response)


@pytest.mark.parametrize("age,current", [(0, True), (1800, True), (1801, False), (-1, False)])
def test_fixed_operational_freshness_window(age, current):
    assert a.availability_current(package(NOW - timedelta(seconds=age)), now=NOW) is current


def test_refresh_updates_status_but_preserves_historical_stats_and_input():
    old = package(NOW - timedelta(hours=2))
    original = copy.deepcopy(old)
    changed = maps(status="Questionable")
    new = a.refresh_availability(old, fetch=lambda team: changed[team], now=NOW)
    assert old == original
    assert new["players"]["BOS"][0]["status"] == "Questionable"
    assert new["players"]["BOS"][0]["gamelog"] == old["players"]["BOS"][0]["gamelog"]
    assert new["team_stats"] == old["team_stats"]
    assert a.availability_current(new, now=NOW)


def test_roster_change_requires_full_extraction_without_mutating_old_package():
    old = package()
    before = copy.deepcopy(old)
    changed = maps()
    changed["BOS"].roster_names = ["new signing", *changed["BOS"].roster_names]
    with pytest.raises(a.RosterChanged):
        a.refresh_availability(old, fetch=lambda team: changed[team], now=NOW)
    assert old == before


def test_started_game_never_queries_source_or_changes_cache():
    old = package()
    old["meta"]["date"] = NOW.isoformat()
    fetch = mock.Mock()
    with pytest.raises(a.AvailabilityUnavailable, match="already started"):
        a.refresh_availability(old, fetch=fetch, now=NOW)
    fetch.assert_not_called()


def test_failed_availability_refresh_leaves_original_file_exactly_unchanged(tmp_path):
    old = package(NOW - timedelta(hours=2))
    path = tmp_path / "game.json"
    path.write_text(json.dumps(old))
    original = path.read_bytes()
    with mock.patch.object(extractor, "fetch_team_injuries", side_effect=a.AvailabilityUnavailable("offline")), \
         mock.patch.object(sys, "argv", ["extractor", "--refresh-availability", str(path)]), \
         pytest.raises(SystemExit) as error:
        extractor.main()
    assert error.value.code == 75
    assert path.read_bytes() == original


def test_legacy_cache_without_provenance_is_stale():
    old = package()
    del old["meta"]["availability"]
    assert not a.availability_current(old, now=NOW)


def test_cached_player_outside_verified_roster_is_excluded_without_injury_donation():
    original=package()
    original['players']['BOS']=[
        {'name':NAMES[0],'advanced':{'USG_PCT':30},'gamelog':{'PTS':[20]}},
        {'name':NAMES[1],'advanced':{'USG_PCT':20},'gamelog':{'PTS':[15]}},
        {'name':'Former Teammate','advanced':{'USG_PCT':50},'gamelog':{'PTS':[30]}},
    ]
    updated=a.apply_availability(original,maps())
    departed=updated['players']['BOS'][2]
    assert departed['roster_verified'] is False
    assert departed['status']=='Not On Verified Roster'
    assert a.classify_injury_status(updated['injuries']['BOS']['Former Teammate'])=='out'
    assert updated['usage_redistribution']['BOS'][NAMES[1]]['bonus_USG']==30  # not 80
    assert departed['gamelog']==original['players']['BOS'][2]['gamelog']
    assert a.availability_current(updated,now=NOW)


def test_refresh_validates_after_request_completion(monkeypatch):
    clock=iter([NOW,NOW+timedelta(seconds=3)])
    monkeypatch.setattr(a,'_utc_now',lambda:next(clock))
    fresh=maps(NOW+timedelta(seconds=1))
    updated=a.refresh_availability(package(NOW-timedelta(hours=1)),fetch=lambda team:fresh[team])
    assert a.availability_current(updated,now=NOW+timedelta(seconds=3))


def test_game_starting_during_refresh_cannot_be_published(monkeypatch):
    old=package();old['meta']['date']=(NOW+timedelta(seconds=2)).isoformat()
    before=copy.deepcopy(old);clock=iter([NOW,NOW+timedelta(seconds=3)])
    monkeypatch.setattr(a,'_utc_now',lambda:next(clock))
    fresh=maps(NOW+timedelta(seconds=1))
    with pytest.raises(a.AvailabilityUnavailable,match='started during'):
        a.refresh_availability(old,fetch=lambda team:fresh[team])
    assert old==before


def test_defender_context_excludes_departed_and_out_but_preserves_reference():
    original=package();original['key_defenders']={'BOS':[{'name':'Former Defender'},{'name':NAMES[0]},{'name':NAMES[1]}],'LAL':[]}
    before=copy.deepcopy(original);fresh=maps();fresh['BOS'][NAMES[1]]='Questionable'
    updated=a.apply_availability(original,fresh)
    assert [d['name'] for d in updated['key_defenders']['BOS']]==[NAMES[1]]
    assert updated['key_defenders_reference']['BOS']==original['key_defenders']['BOS']
    assert not updated['meta']['defender_availability']['actual_matchups_verified']
    assert updated['meta']['defender_availability']['teams']['BOS']['excluded']==[
        {'name':'Former Defender','reason':'not_on_verified_roster'},
        {'name':NAMES[0],'reason':'known_unavailable'}]
    assert original==before
    assert a.apply_availability(updated,fresh)==updated
    recovered=a.apply_availability(updated,maps(status='Active'))
    assert [d['name'] for d in recovered['key_defenders']['BOS']]==[NAMES[0],NAMES[1]]


def test_unverified_defender_roster_is_explicitly_unavailable():
    original=package();original['key_defenders']={'BOS':[{'name':NAMES[1]}]}
    updated=a.apply_availability(original,{'BOS':{},'LAL':{}})
    assert updated['key_defenders']['BOS']==[]
    assert updated['meta']['defender_availability']['teams']['BOS']['status']=='roster_unverified'
    assert not a.availability_current(updated,now=NOW)


def test_full_defender_reference_allows_filter_before_top_eight_limit():
    data={str(i):{'name':f'Former {i}','team':'BOS','D_FGA_unit':'total_attempts','D_FGA':30,'PCT_PLUSMINUS':-.1+i*.001} for i in range(9)}
    data['current']={'name':NAMES[1],'team':'BOS','D_FGA_unit':'total_attempts','D_FGA':30,'PCT_PLUSMINUS':.1}
    assert len(extractor.key_defenders_for_team(data,'BOS'))==8
    original=package();original['key_defenders']={'BOS':extractor.key_defenders_for_team(data,'BOS',limit=None)}
    updated=a.apply_availability(original,maps())
    assert [d['name'] for d in updated['key_defenders']['BOS']]==[NAMES[1]]
    assert len(updated['key_defenders_reference']['BOS'])==10


def test_audit_injury_name_and_status_definitions_disagree():
    from nba_identity import availability_name_key, player_name_key
    assert availability_name_key("Smith Jr., John") == availability_name_key("John Smith")
    assert player_name_key("Smith Jr., John") != player_name_key("John Smith")
    import importlib.util
    research = NBA / "research" / "colab_boxscore_context.py"
    spec = importlib.util.spec_from_file_location("audit_boxscore_context", research)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert a.classify_injury_status("Suspended") == "out"
    assert not module.is_injury_out_status("Suspended")


def test_audit_scoreboard_failure_is_indistinguishable_from_empty(monkeypatch):
    get = mock.Mock(side_effect=TimeoutError("offline"))
    monkeypatch.setattr(extractor.requests, "get", get)
    assert extractor.fetch_espn_scoreboard("20261226") == []
    assert get.call_count == 1
    response = mock.Mock()
    response.json.return_value = {"events": []}
    get.side_effect = None
    get.return_value = response
    assert extractor.fetch_espn_scoreboard("20261226") == []


def test_audit_roster_change_between_responses_marks_old_player_unverified():
    initial = package()
    revised = maps()
    revised["BOS"].roster_names = [a.player_name_key(n) for n in NAMES[1:]] + ["new player"]
    result = a.apply_availability(initial, revised)
    assert result["players"]["BOS"][0]["status"] == "Not On Verified Roster"
    assert result["players"]["LAL"][0]["status"] == "Out"


def test_audit_game_filter_accepts_partial_tag():
    import ast
    import inspect
    tree = ast.parse(inspect.getsource(extractor))
    matches = [node.test for node in ast.walk(tree) if isinstance(node, ast.If)
               and ast.unparse(node.test) == "g['tag'] == mt or mt in g['tag'] or mt in g['name']"]
    assert len(matches) == 1
    predicate = compile(ast.Expression(matches[0]), "<game filter>", "eval")
    game = {"tag": "BOS_LAL", "name": "Boston at Los Angeles"}
    assert eval(predicate, {"g": game, "mt": "BOS"})
    assert not eval(predicate, {"g": game, "mt": "MIA"})


def test_audit_open_breaker_does_not_stop_scoreboard_paths(monkeypatch):
    import io
    import nba_schedule
    import nba_espn_http
    blocked = mock.Mock(return_value=9999999999)
    monkeypatch.setattr(nba_espn_http, "blocked_until", blocked)
    urlopen = mock.Mock(side_effect=lambda *a, **k: io.BytesIO(b'{"events":[]}'))
    get = mock.Mock()
    get.return_value.json.return_value = {"events": []}
    monkeypatch.setattr(nba_schedule.request, "urlopen", urlopen)
    monkeypatch.setattr(extractor.requests, "get", get)
    assert nba_schedule.load_espn_schedule("2026-12-26") == (set(), True)
    assert extractor.fetch_espn_scoreboard("20261226") == []
    assert (urlopen.call_count, get.call_count, blocked.call_count) == (2, 1, 0)


def test_audit_clock_boundary_changes_default_date_and_season(monkeypatch):
    from datetime import datetime as real_datetime
    from zoneinfo import ZoneInfo
    instant = real_datetime(2026, 6, 30, 14, 30, tzinfo=timezone.utc)
    class Clock(real_datetime):
        @classmethod
        def now(cls, tz=None):
            return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)
    monkeypatch.setattr(extractor, "datetime", Clock)
    calls = []
    monkeypatch.setattr(extractor, "fetch_espn_scoreboard", lambda day: calls.append(day) or [])
    monkeypatch.setattr(sys, "argv", ["extractor", "--game", "BOS_LAL"])
    with pytest.raises(SystemExit):
        extractor.main()
    assert calls == ["20260629", "20260630"]
    assert instant.astimezone(ZoneInfo("Australia/Sydney")).date().isoformat() == "2026-07-01"
    assert extractor.nba_season_for_date("invalid") == "2025-26"


@pytest.mark.parametrize("instant", [datetime(2026, 6, 30, 14, 30, tzinfo=timezone.utc),
                                      datetime(2026, 12, 31, 13, 30, tzinfo=timezone.utc)])
def test_extracted_at_records_sydney_offset(monkeypatch, instant):
    from datetime import datetime as real_datetime
    class Clock(real_datetime):
        @classmethod
        def now(cls, tz=None):
            return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)
    monkeypatch.setattr(extractor, "datetime", Clock)
    game = {"name": "Boston at LA", "date": "2026-12-26T15:00:00Z",
            "away": {"abbreviation": "BOS", "name": "Boston"},
            "home": {"abbreviation": "LAL", "name": "LA"}}
    monkeypatch.setattr(extractor, "fetch_team_roster", lambda *a: [])
    monkeypatch.setattr(extractor, "fetch_team_injuries", lambda *a: {})
    monkeypatch.setattr(extractor, "apply_availability", lambda package, maps: package)
    import nba_minutes
    monkeypatch.setattr(nba_minutes, "game_context", lambda *a: {})
    result = extractor.extract_single_game(game, {}, {}, {}, {})
    captured = datetime.fromisoformat(result["meta"]["extracted_at"])
    assert captured == instant
    assert captured.utcoffset() == instant.astimezone(extractor.SYDNEY).utcoffset()


def test_audit_cli_partial_game_depends_on_schedule_order(monkeypatch):
    games = [{"tag": tag, "name": name, "date": "2026-12-26T01:00:00Z"}
             for tag, name in [("LAC_MIA", "LA Clippers at Miami"), ("BOS_LAL", "Boston at LA Lakers")]]
    monkeypatch.setattr(extractor, "fetch_espn_scoreboard", lambda day: games if day == "20261225" else [])
    monkeypatch.setattr(extractor, "event_sydney_date", lambda event: datetime(2026, 12, 26).date())
    monkeypatch.setattr(extractor, "parse_espn_events", lambda events: events)
    def league(_season, _date, sources):
        sources.update(team_stats={}, player_advanced={})
        return {"x": 1}, {"x": 1}
    monkeypatch.setattr(extractor, "espn_league_tables", league)
    monkeypatch.setattr(extractor, "fetch_with_season_fallback", lambda *a, **k: ({"x": 1}, {}))
    monkeypatch.setattr(extractor.nba_opportunities, "fetch_sources", lambda *a: {})
    monkeypatch.setattr(extractor.nba_team_context, "fetch_bundle", lambda *a: {})
    monkeypatch.setattr(sys, "argv", ["extractor", "--date", "20261226", "--game", "LA"])
    selected = []
    def capture(game, *args, **kwargs):
        selected.append(game["tag"])
        raise RuntimeError("captured")
    monkeypatch.setattr(extractor, "extract_single_game", capture)
    for _ in range(2):
        with pytest.raises(RuntimeError, match="captured"):
            extractor.main()
        games.reverse()
    assert selected == ["LAC_MIA", "BOS_LAL"]


def test_audit_extraction_uses_two_contradictory_roster_responses(monkeypatch):
    game = {"name": "Boston at LA", "date": "2026-12-26T15:00:00Z",
            "away": {"abbreviation": "BOS", "name": "Boston"},
            "home": {"abbreviation": "LAL", "name": "LA"}}
    roster = mock.Mock(side_effect=lambda *a: [{"player_id": "1", "name": NAMES[0]}])
    availability = mock.Mock(side_effect=lambda *a: a_map())
    def a_map():
        return a.InjuryMap({}, [a.player_name_key(n) for n in NAMES[1:]] + ["new player"], NOW.isoformat())
    monkeypatch.setattr(extractor, "fetch_team_roster", roster)
    monkeypatch.setattr(extractor, "fetch_team_injuries", availability)
    monkeypatch.setattr(extractor, "fetch_player_gamelog", lambda *a, **k: {})
    import nba_minutes
    monkeypatch.setattr(nba_minutes, "game_context", lambda *a: {})
    result = extractor.extract_single_game(game, {}, {}, {}, {})
    assert roster.call_count == availability.call_count == 2
    assert result["players"]["BOS"][0]["status"] == "Not On Verified Roster"


def test_extractor_espn_alias_map_preserves_existing_values():
    assert extractor.TEAM_ABBR_ESPN_MAP == {"GSW": "GS", "NOP": "NO", "NYK": "NY",
                                           "SAS": "SA", "UTA": "UTAH", "WAS": "WSH"}
