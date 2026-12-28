import json
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import review_context_tennis as C
import sqlite_payload_archive

SEEN = "2026-12-20T10:00:00Z"
REFS = [{"id": 1, "player_id": 10, "created_at": SEEN}, {"id": 2, "player_id": 20, "created_at": SEEN}]


def db():
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    con.executescript("""CREATE TABLE players(id INTEGER, name TEXT); CREATE TABLE matches(id INTEGER, player_a_id INTEGER, player_b_id INTEGER);
        CREATE TABLE feature_snapshots(id INTEGER, match_id INTEGER, player_id INTEGER, features_json TEXT, data_quality_score INTEGER, created_at TEXT);
        CREATE TABLE match_results(id INTEGER, match_id INTEGER, winner_player_id INTEGER, score_json TEXT);
        INSERT INTO players VALUES(10,'Ann'),(20,'Bea'); INSERT INTO matches VALUES(5,10,20);""")
    for i, player, name in ((1, 10, "Ann"), (2, 20, "Bea")):
        features = {"name": name, "current_rank": {"value": 100 * i, "provenance": {"warnings": ["ranking_old"]}}, "overall_elo": {"value": 1500.5}}
        con.execute("INSERT INTO feature_snapshots VALUES(?,5,?,?,65,?)", (i, player, json.dumps(features), SEEN))
    con.execute("INSERT INTO match_results VALUES(1,5,20,?)", (json.dumps({"player_a_aces": 3, "player_b_aces": 0, "retired": True}),))
    return con


def test_pregame_uses_only_the_exact_snapshots_named_in_the_evidence():
    text = C.pregame_text(db(), 5, REFS)
    assert "世界排名：100（警告：ranking_old）" in text and "整體 Elo：1500.500" in text and "距上仗日數：冇資料" in text
    assert "贏方" not in text and "ACE" not in text
    assert C.pregame_text(db(), 5, REFS[:1]) is None                                       # 少一位球員就當冇
    assert C.pregame_text(db(), 5, [REFS[0], {**REFS[1], "created_at": "2026-12-20T09:00:00Z"}]) is None   # 時間唔夾
    assert C.pregame_text(db(), 6, REFS) is None


def test_pregame_still_reads_snapshots_after_retention_compaction():
    con = db()
    before = C.pregame_text(con, 5, REFS)
    sqlite_payload_archive.compact_payloads(con, "feature_snapshot", "features_json!=''")
    assert con.execute("SELECT features_json FROM feature_snapshots WHERE id=1").fetchone()[0] == ""
    assert C.pregame_text(con, 5, REFS) == before


def test_pregame_elo_follows_the_prediction_sealed_with_the_pick():
    con = db()
    con.execute("CREATE TABLE predictions(id INTEGER, match_id INTEGER, pricing_json TEXT)")
    backbone = {"player_a": {"overall": 1710.601, "surface": 1710.601},
                "player_b": {"overall": 1654.258, "surface": 1654.258}}
    inputs = {"surface": "clay", "z_rating_overall": 0.0, "z_rating_surface": -0.5658813}
    snapshot = {"shadow_backbone": backbone, "ml_alone_inputs": inputs}
    for pid, model in enumerate(({"elo_version": "v2", "ml_alone": {"used": True}},
                                 {"elo_version": "v2", "ml_alone": {"used": False}},
                                 {"elo_version": "v2"}), 1):
        con.execute("INSERT INTO predictions VALUES(?,5,?)",
                    (pid, json.dumps({"pricing": {"model": model}, "feature_snapshot": snapshot})))

    text = C.pregame_text(con, 5, REFS, 1)
    actual, comparison = text.split("## 舊公式 v2 實力分（只作對照）")
    assert "機器學習 A" in actual and "場地：clay" in actual
    assert "整體 Elo log-odds：0.0" in actual and "場地 Elo log-odds：-0.5658813" in actual
    assert "1710.601" not in actual and "球員 A：整體 1710.601" in comparison
    for pid in (2, 3):
        formula = C.pregame_text(con, 5, REFS, pid)
        assert "正式勝算實際用嘅實力分" in formula and "球員 A：整體 1710.601" in formula
        assert "機器學習 A" not in formula
    assert C.pregame_text(con, 5, REFS, 1) == text
    assert "1710.601" not in C.pregame_text(con, 5, REFS, 99)


@pytest.mark.parametrize("inputs,version", [(None, "v2"), ({"missing": "缺場地"}, "v2"),
                                            ({"surface": "clay", "z_rating_surface": None}, "v1")])
def test_used_a_without_complete_sealed_elo_reports_missing(inputs, version):
    con = db()
    con.execute("CREATE TABLE predictions(id INTEGER, match_id INTEGER, pricing_json TEXT)")
    backbone = {"player_a": {"overall": 1700, "surface": 1700}, "player_b": {"overall": 1600, "surface": 1600}}
    data = {"pricing": {"model": {"ml_alone": {"used": True}, "elo_version": version}},
            "feature_snapshot": {"ml_alone_inputs": inputs, "shadow_backbone": backbone}}
    con.execute("INSERT INTO predictions VALUES(1,5,?)", (json.dumps(data),))
    text = C.pregame_text(con, 5, REFS, 1)
    assert "機器學習 A" in text and "封存輸入未齊" in text
    assert "正式勝算實際用嘅實力分" not in text
    assert ("舊公式 v2 實力分（只作對照）" in text) == (version == "v2")


def test_postgame_merges_agreeing_sources_and_drops_disputed_results():
    con = db()
    full = {"player_a_sets": 0, "player_b_sets": 2, "player_a_games": 5, "player_b_games": 12, "player_a_aces": 3, "player_b_aces": 0,
            "sets": [{"player_a_games": 2, "player_b_games": 6}, {"player_a_games": 3, "player_b_games": 6}]}
    con.execute("UPDATE match_results SET score_json=?", (json.dumps(full),))
    con.execute("INSERT INTO match_results VALUES(2,5,20,'{}')")                              # 較新但冇比分
    lines = C.postgame_lines(con, 5)
    assert "ACE：Ann 3，Bea 0" in lines and "比分：2-6 3-6" in lines
    con.execute("INSERT INTO match_results VALUES(3,5,10,'{}')")                              # 另一來源話對手贏
    assert C.postgame_lines(con, 5) == ["賽果來源互相矛盾，唔列比分"]


def test_postgame_lines_keep_zero_and_flag_retirement():
    lines = C.postgame_lines(db(), 5)
    assert lines[0] == "贏方：Bea（對手中途退賽）" and "ACE：Ann 3，Bea 0" in lines
    assert C.postgame_lines(db(), 6) == []
