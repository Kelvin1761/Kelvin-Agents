import json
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
        "meta": {"game_id": "7", "date": "2026-12-23T00:00Z", "extracted_at": extracted, "availability": {"captured_at_max": extracted}},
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


def test_pregame_context_only_when_provably_before_tip(tmp_path):
    game(tmp_path)
    before, after = C.extras("2026-12-23", "BBB_AAA", LEG, root=tmp_path, get=lambda *_: PAYLOAD)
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


def test_pregame_context_says_injury_list_may_postdate_the_pick(tmp_path):
    game(tmp_path)
    text = C.extras("2026-12-23", "BBB_AAA", LEG, root=tmp_path, get=lambda *_: None)[0]
    assert "傷停更新時間 2026-12-22T09:00:00+00:00" in text and "唔可以話揀注嗰刻已經知" in text


def test_packet_keeps_phases_apart(tmp_path):
    out = RI.build_nba_packet({"event": "BBB @ AAA"}, LEG, tmp_path, ("賽前背景文字", "比賽經過文字"))
    assert (out / "pre" / "PRE_context.md").read_text() == "賽前背景文字" and not (out / "pre" / "POST_game.md").exists()
    assert (out / "post" / "POST_game.md").read_text() == "比賽經過文字" and not (out / "post" / "PRE_context.md").exists()
    assert "未封存" not in (out / "pre" / "PRE_leg.json").read_text()


def test_lost_featured_picks_are_cases_too():
    picks = [{"event": "BBB @ AAA", "pick": "A One PTS 細 14.5", "state": s, "odds": 1.9, "p_model": .6} for s in ("lost", "won", "void")]
    ((combo, leg),) = RI._extract_nba_cases({"featured": picks})
    assert combo["game_tag"] == "BBB_AAA" and (leg["player"], leg["market_code"], leg["side"], leg["line"]) == ("A One", "pts", "under", 14.5)
