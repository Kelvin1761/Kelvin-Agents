"""EXP-20261222-42 補位：官方計數、獨立 kind、人手補記限制。"""
import importlib.util
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(REPO / "Horse_Racing_Dashboard/backend"))
from services import nba_tracking as t  # noqa: E402
import nba_featured_card as card  # noqa: E402

PICK = {"rule": t.BACKFILL_RULE, "player": "John Collins", "team": "DET", "market": "pts", "stat": "PTS", "ou_line": 14.5,
        "side": "under", "price": 1.8, "edge": .0618, "p_model": .5831, "p_fair": .5213, "milestone_line": 15.0}
ODDS = {"event_start_time": "2026-12-23T12:10:00+11:00"}


def _manual(tmp_path, **change):
    path = tmp_path / "forward/featured_backfill_manual_v1.jsonl"
    path.parent.mkdir(exist_ok=True)
    row = {"day": "2026-12-23", "game_tag": "DET_OKC", "snapshot_id": "snap", "recorded_at": "2026-12-22T21:30:00+11:00", "pick": PICK, **change}
    path.write_text(json.dumps(row) + "\n")
    return t._backfill_pick([tmp_path], "2026-12-23", "DET_OKC", tmp_path / "snap/Game.md", {}, ODDS, "P")


def test_rule_module_and_dashboard_agree():
    from nba_engine import featured
    assert featured.BACKFILL_RULE == t.BACKFILL_RULE


def test_manual_record_must_match_snapshot_and_precede_tip(tmp_path):
    assert _manual(tmp_path) == (PICK, "2026-12-22T21:30:00+11:00")
    for bad in ({"snapshot_id": "other"}, {"game_tag": "A_B"}, {"recorded_at": "2026-12-23T12:10:00+11:00"},
                {"pick": {**PICK, "rule": "nba-featured-ou-v2"}}, {"pick": {**PICK, "player": "Other"}},
                {"pick": {**PICK, "price": 1.95}}):
        assert _manual(tmp_path, **bad) == (None, None)
    _manual(tmp_path, day="2026-12-24")
    assert t._backfill_pick([tmp_path], "2026-12-24", "DET_OKC", tmp_path / "snap/Game.md", {}, ODDS, "P") == (None, None)
    assert t._backfill_pick([], "2026-12-24", "DET_OKC", tmp_path / "x", {"featured_backfill": [PICK]}, ODDS, "P") == (PICK, "P")


def test_card_and_postgame_include_backfill(tmp_path):
    (tmp_path / "Game_DET_OKC_Full_Analysis.md.market_legs.json").write_text(json.dumps(
        {"featured": [], "featured_backfill": [PICK], "featured_v1_shadow": [{**PICK, "player": "Nikola Topic", "edge": .13}]}))
    text = card.card("2026-12-23", card.snapshot_picks(tmp_path))
    assert "John Collins" in text and "（補位）" in text
    for i, broken in enumerate((7, [{"edge": .1}], [None])):   # 壞補位唔可以拖冧成張卡
        (tmp_path / "Game_A_B_Full_Analysis.md.market_legs.json").write_text(json.dumps(
            {"featured": [], "featured_backfill": broken, "featured_v1_shadow": [{**PICK, "player": "X"}]}))
        assert card.card("2026-12-23", card.snapshot_picks(tmp_path)) == text
    rows = [{"day": "2026-12-23", "tracking_kind": "featured_backfill", "state": "won", "odds": 1.8, "legs": [{**PICK, "actual": 10}]}]
    assert "1 注｜中 1" in card.postgame_lines("2026-12-23", rows)


def test_monitor_judges_first_100_once(tmp_path):
    spec = importlib.util.spec_from_file_location("backfill_eval", REPO / "docs/experiments/patches/nba_featured_backfill/evaluate.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    rows = [{"day": f"2027-01-{i % 25 + 1:02d}", "id": str(i), "odds": 1.8, "state": "won" if i % 2 else "lost"} for i in range(120)]
    assert m.evaluate(out_dir=tmp_path, rows=rows[:99])["FEATURED_BACKFILL"]["status"] == "not_ready"
    out = m.evaluate(out_dir=tmp_path, rows=rows, only="FEATURED_BACKFILL")["FEATURED_BACKFILL"]
    assert out["n_bets"] == 100 and out["withdraw"] is True and out["pass"] is False
    assert m.evaluate(out_dir=tmp_path, rows=[])["FEATURED_BACKFILL"] == out

    even = [{"day": "2027-01-01", "id": str(i), "odds": 1.9, "state": "won" if i < 50 else "lost"} for i in range(100)]
    assert m.evaluate(out_dir=tmp_path / "even", rows=even)["FEATURED_BACKFILL"]["withdraw"] is False   # 啱啱 −5% 唔撤
    import nba_forward_tracker as tracker
    test = next(x for x in tracker.FORWARD_TESTS if x.key == "featured_backfill")
    assert "建議撤走補位" in tracker._verdict(out) and "100 注" in tracker._numbers(test, out)
    assert "12/100 注" in tracker.summary_line({"featured_backfill": {"bets": 12, "checkpoint": {"bets": 100}, "ready": False}})
