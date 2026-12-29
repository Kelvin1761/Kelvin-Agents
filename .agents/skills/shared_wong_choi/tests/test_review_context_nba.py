import hashlib
import json
import pytest
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import review_context_nba as C
import review_investigator as RI

LEG = {"selection": "A One (AAA) PTS 15+", "player": "A One", "team": "AAA", "market": "得分", "market_code": "pts", "line": 15.0,
       "side": "over", "state": "lost", "actual": 9.0}
START = datetime(2026, 12, 23, 0, 0, tzinfo=timezone.utc)


def game(tmp_path, *, extracted="2026-12-22T09:00:00+00:00", written=-3600):
    folder = tmp_path / "2026-12-23 NBA Analysis"
    folder.mkdir()
    path = folder / "nba_game_data_BBB_AAA.json"
    player = {"name": "A One", "status": "Active", "position": "G", "advanced": {"USG_PCT": 22.8},
              "gamelog": {"PTS": [20, 10], "MIN": [30, 31], "FGA": [12, 11], "games_played": 2, "l10_dates": ["DEC 20"], "l10_matchups": ["AAA @ CCC"]}}
    path.write_text(json.dumps({
        "meta": {"away": {"abbr": "BBB"}, "home": {"abbr": "AAA"}, "game_id": "7", "date": "2026-12-23T00:00Z", "extracted_at": extracted, "availability": {"captured_at_max": extracted}},
        "team_stats": {"BBB": {"DEF_RATING": 114.6, "DEF_RANK": 18, "PACE": 97.4}}, "players": {"AAA": [player], "BBB": []},
        "injuries": {"BBB": {"B Two": "Out"}},
        "opponent_context": {"AAA": {"opponent": "BBB", "allowed": {"PTS": [100.0, 110.0]}, "league_avg": {"PTS": 112.0}}}}))
    os.utime(path, (START.timestamp() + written,) * 2)
    return path


PAYLOAD = {
    "header": {"competitions": [{"status": {"type": {"completed": True}}, "competitors": [
        {"team": {"abbreviation": "AAA"}, "score": "99", "linescores": [{"displayValue": "20"}]}]}]},
    "boxscore": {"players": [{"team": {"abbreviation": "AAA"}, "statistics": [{"names": ["MIN", "PTS"], "athletes": [
        {"athlete": {"id": "1", "displayName": "A One"}, "starter": True, "stats": ["20", "9"]},
        {"athlete": {"id": "2", "displayName": "A Two"}, "didNotPlay": True, "reason": "KNEE"}]}]}]},
    "plays": [{"participants": [{"athlete": {"id": "1"}}], "period": {"number": 1}, "scoringPlay": True, "scoreValue": 3, "type": {"text": "Jump Shot"}},
              *[{"participants": [{"athlete": {"id": "1"}}], "period": {"number": 2}, "clock": {"displayValue": "1:15"}, "type": {"text": t}}
                for t in ("Offensive Foul", "Offensive Foul Turnover")]],
    "article": {"type": "Recap", "gameId": "7", "headline": "H", "story": "<p>A One left early &amp; sat.</p>"}}


PICK = {"snapshot_id": "selected", "published_at": "2026-12-22T10:00:00+00:00"}


def seal(path, *, captured=None, published=None, side_conflict=False, book_tip="2026-12-23T00:10Z"):
    data = json.loads(path.read_text())
    data["meta"]["availability"].update(status="verified", captured_at_max=captured or "2026-12-22T09:30:00+00:00")
    data["injuries"]["AAA"] = {}
    folder = path.parent / "_prediction_snapshots" / PICK["snapshot_id"]
    folder.mkdir(parents=True)
    report = "Game_BBB_AAA_Full_Analysis.md"
    files = {report: b"pick", path.name: json.dumps(data).encode(),
             "Sportsbet_Odds_BBB_AAA.json": json.dumps({"event_start_time": book_tip, "sportsbet_event_id": 123,
                 "away_team": "BBB", "home_team": "AAA", "target_analysis_date": "2026-12-23"}).encode(),
             report + ".market_legs.json": json.dumps({"report_sha256": hashlib.sha256(b"pick").hexdigest(),
                 "availability": {"meta": data["meta"], "injuries": {} if side_conflict else data["injuries"]}}).encode()}
    for name, raw in files.items():
        (folder / name).write_bytes(raw)
    (folder / "manifest.json").write_text(json.dumps({"sport": "nba", "target_date": "2026-12-23",
        "append_only": True, "created_at": published or PICK["published_at"], "snapshot_role": "production",
        "game_tags": ["BBB_AAA"], "files": [{"name": n, "sha256": hashlib.sha256(v).hexdigest(), "bytes": len(v)}
                                             for n, v in files.items()]}))
    return folder


@pytest.fixture
def firewall(monkeypatch):
    from Horse_Racing_Dashboard.backend.services import multisport_exporter
    monkeypatch.setattr(multisport_exporter, "nba_publication_firewall", lambda *a, **kw: (True, []))


def test_pregame_context_only_when_provably_before_tip(tmp_path, firewall):
    seal(game(tmp_path))
    before, after = C.extras("2026-12-23", "BBB_AAA", LEG, root=tmp_path, pick=PICK, get=lambda *_: PAYLOAD)
    assert "防守效率 114.6" in before and "B Two（Out）" in before and "[20, 10]" in before
    assert "A One left early & sat." in after and "{1: 3}" in after and after.count("第2節 1:15") == 1 and "A Two" in after
    assert "left early" not in before                                   # 賽後文字唔可以走入賽前檔


def test_file_written_after_tip_is_not_context(tmp_path):
    game(tmp_path, written=60)
    assert C.load_pregame("2026-12-23", "BBB_AAA", tmp_path) is None


def test_late_extraction_and_missing_file_are_not_context(tmp_path):
    game(tmp_path, extracted="2026-12-23T00:00:00+00:00")
    assert C.extras("2026-12-23", "BBB_AAA", LEG, root=tmp_path, get=lambda *_: PAYLOAD)[0] is None
    assert "A One left early" in C.extras("2026-12-23", "BBB_AAA", LEG, root=tmp_path, get=lambda *_: PAYLOAD)[1]   # 賽後照有
    assert C.extras("2026-12-24", "BBB_AAA", LEG, root=tmp_path, get=lambda *_: PAYLOAD) == (None, None)


def test_unfinished_game_or_other_article_gives_no_report():
    live = json.loads(json.dumps(PAYLOAD))
    live["header"]["competitions"][0]["status"]["type"]["completed"] = False
    assert C.postgame_text(live, LEG, "7") is None
    assert "left early" not in C.postgame_text({**PAYLOAD, "article": {**PAYLOAD["article"], "gameId": "8"}}, LEG, "7")


def test_missing_play_by_play_is_not_reported_as_no_fouls():
    text = C.postgame_text({**PAYLOAD, "plays": []}, LEG, "7")
    assert "冇逐球資料" in text and "犯規時間：冇\n" not in text


def test_later_injuries_stay_in_post_even_on_rerun(tmp_path, firewall):
    path = game(tmp_path)
    seal(path)
    latest = json.loads(path.read_text())
    latest["injuries"] = {"AAA": {}, "BBB": {"B Two": "Questionable"}}
    latest["meta"]["availability"].update(status="verified", captured_at_max="2026-12-22T12:00:00Z")
    path.write_text(json.dumps(latest))
    os.utime(path, (START.timestamp() - 100,) * 2)
    for _ in range(2):
        timing = {}
        pre, post = C.extras("2026-12-23", "BBB_AAA", LEG, pick=PICK, timing=timing, root=tmp_path, get=lambda *_: None)
        assert "B Two（Out）" in pre and "Questionable" not in pre
        assert "Out → Questionable" in post and timing["snapshot_id"] == "selected"
    assert C.extras("2026-12-23", "BBB_AAA", LEG, root=tmp_path, get=lambda *_: None)[0] is None


@pytest.mark.parametrize("reason", ["wrong_id", "wrong_clock", "injury_at_seal", "tip", "hash", "sidecar"])
def test_unverifiable_pick_is_never_filled_from_day_folder(tmp_path, firewall, reason):
    pick = dict(PICK)
    if reason == "tip":
        pick["published_at"] = START.isoformat()
    folder = seal(game(tmp_path), published=pick["published_at"], side_conflict=reason == "sidecar",
                  captured=PICK["published_at"] if reason == "injury_at_seal" else None)
    if reason == "hash":
        (folder / "nba_game_data_BBB_AAA.json").write_text("{}")
    if reason == "wrong_id":
        pick["snapshot_id"] = "different"
    if reason == "wrong_clock":
        pick["published_at"] = "2026-12-22T10:00:01Z"
    assert C.extras("2026-12-23", "BBB_AAA", LEG, root=tmp_path, pick=pick, get=lambda *_: None)[0] is None


def test_packet_keeps_phases_apart(tmp_path):
    out = RI.build_nba_packet({"event": "BBB @ AAA"}, LEG, tmp_path, ("賽前背景文字", "比賽經過文字"))
    assert (out / "pre" / "PRE_context.md").read_text() == "賽前背景文字" and not (out / "pre" / "POST_game.md").exists()
    assert (out / "post" / "POST_game.md").read_text() == "比賽經過文字" and not (out / "post" / "PRE_context.md").exists()
    assert "未封存" not in (out / "pre" / "PRE_leg.json").read_text()


def test_lost_featured_picks_are_cases_too():
    picks = [{"event": "BBB @ AAA", "pick": "A One PTS 細 14.5", "state": s, "odds": 1.9, "p_model": .6} for s in ("lost", "won", "void")]
    ((combo, leg),) = RI._extract_nba_cases({"featured": picks})
    assert combo["game_tag"] == "BBB_AAA" and (leg["player"], leg["market_code"], leg["side"], leg["line"]) == ("A One", "pts", "under", 14.5)

@pytest.mark.parametrize("book_tip, accepted", [
    ("2026-12-23T00:15Z", True), ("2026-12-23T00:15:01Z", False),
    ("2026-12-22T23:50Z", True),
])
def test_pick_uses_existing_two_source_start_contract(tmp_path, firewall, book_tip, accepted):
    seal(game(tmp_path), book_tip=book_tip)
    before, _ = C.extras("2026-12-23", "BBB_AAA", LEG, root=tmp_path, pick=PICK, get=lambda *_: None)
    assert bool(before) == accepted


def test_rerun_without_verified_context_removes_prior_packet_file(tmp_path):
    RI.build_nba_packet(PICK, LEG, tmp_path, ("舊成功版本", "舊賽後更新"))
    RI.build_nba_packet(PICK, LEG, tmp_path)
    assert "未封存" in (tmp_path / "pre/PRE_leg.json").read_text()
    assert not (tmp_path / "pre/PRE_context.md").exists()
    assert not (tmp_path / "post/POST_game.md").exists()


def test_conflicting_team_clock_excludes_the_later_list_only(tmp_path, firewall):
    path = game(tmp_path)
    seal(path)
    latest = json.loads(path.read_text())
    latest["injuries"] = {"AAA": {}, "BBB": {"Different": "Out"}}
    latest["meta"]["availability"].update(status="verified", captured_at_max="2026-12-22T12:00:00Z",
        team_captured_at={"AAA": START.isoformat(), "BBB": "2026-12-22T12:00:00Z"})
    path.write_text(json.dumps(latest))
    os.utime(path, (START.timestamp() - 100,) * 2)
    pre, post = C.extras("2026-12-23", "BBB_AAA", LEG, pick=PICK, root=tmp_path, get=lambda *_: None)
    assert "B Two（Out）" in pre and post is None


def test_other_teams_refresh_cannot_date_a_changed_injury(tmp_path, firewall):
    path = game(tmp_path)
    seal(path)
    data = json.loads(path.read_text())
    data["injuries"] = {"AAA": {"New": "Out"}, "BBB": {"B Two": "Questionable"}}
    data["meta"]["availability"].update(status="verified", captured_at_max="2026-12-22T12:00:00Z",
        team_captured_at={"AAA": "2026-12-22T12:00:00Z", "BBB": PICK["published_at"]})
    path.write_text(json.dumps(data))
    os.utime(path, (START.timestamp() - 100,) * 2)
    pre, post = C.extras("2026-12-23", "BBB_AAA", LEG, root=tmp_path, pick=PICK, get=lambda *_: None)
    assert "B Two（Out）" in pre and "AAA New：未列 → Out" in post
    assert "Questionable" not in post and "BBB" in post and "未核實" in post
