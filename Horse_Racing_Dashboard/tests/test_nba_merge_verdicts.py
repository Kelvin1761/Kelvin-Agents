"""舊快照同新一輪合併：逐場判斷同正式核銷都要贏過「保留已發佈」規則。"""
import copy
import json
import sys
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parents[1] / "backend")]
from generate_static import _merge_sports_feed
from services.multisport_exporter import export_nba_snapshot, nba_no_firewall
from services.nba_tracking import build_tracking
from test_multisport_exporter import write_nba_report

DAY = "2026-10-26"
A, B = "CHI_WAS", "BOS_DET"


def _game(folder, tag, combos=True):
    folder.mkdir(exist_ok=True)
    (folder / f"Sportsbet_Odds_{tag}.json").write_text(json.dumps({
        "target_analysis_date": DAY, "game_tag": tag, "source": "sportsbet.com.au",
        "player_props": {"PTS": {"Zach LaVine": {"line": "24+", "odds": 1.72}}}}))
    report = write_nba_report(folder, tag, price=3.2)
    if not combos:
        path = Path(str(report) + ".market_legs.json")
        path.write_text(json.dumps({**json.loads(path.read_text()), "combos": []}))
    return report


def _export(root, firewall=nba_no_firewall):
    return export_nba_snapshot(root, target_date=DAY, firewall=firewall)


def _merge(old, new, today=DAY):
    return _merge_sports_feed({"sports": {"nba": copy.deepcopy(old)}}, {"sports": {"nba": new}}, today=today)["sports"]["nba"]


@pytest.fixture
def day(tmp_path):
    """兩場都有舊 BET；之後兩場重做，都冇合格組合。"""
    folder = tmp_path / f"{DAY} NBA Analysis"
    for tag in (A, B):
        _game(folder, tag)
    old = _export(tmp_path)
    assert old["validation_status"] == "valid" and len(old["recommendations"]) == 2
    for tag in (A, B):
        _game(folder, tag, combos=False)
    return tmp_path, folder, old


def _tags(feed):
    return [row["id"].split(":")[2] for row in feed["recommendations"]]


def test_one_mismatched_report_does_not_revive_the_old_bets(day):
    root, folder, old = day
    assert _tags(_merge(old, _export(root))) == []
    (folder / f"Game_{A}_Full_Analysis.md").write_text("換咗報告，同 sidecar 對唔上")
    new = _export(root)
    assert new["game_status"] == {A: "rejected", B: "no_combo"}
    merged = _merge(old, new)
    assert _tags(merged) == [] and merged["validation_status"] == "blocked"
    assert {g["game_tag"] for g in merged["latest_analysis"]["games"]} == {A, B}


def test_only_the_game_without_a_source_keeps_its_published_bet(day):
    root, folder, old = day
    (folder / f"Sportsbet_Odds_{A}.json").unlink()
    new = _export(root)
    assert new["game_status"] == {A: "source_missing", B: "no_combo"}
    merged = _merge(old, new)
    assert _tags(merged) == [A] and merged["validation_status"] == "partial"
    assert any(w.startswith("preserved_from_live_snapshot") for w in merged["warnings"])
    # 賽日過咗就唔可以再保留。
    assert _tags(_merge(old, new, today="2026-10-27")) == []


def test_a_new_bet_and_a_missing_source_are_both_shown(day):
    root, folder, old = day
    _game(folder, B)
    (folder / f"Sportsbet_Odds_{A}.json").unlink()
    assert sorted(_tags(_merge(old, _export(root)))) == [B, A]


def test_firewall_that_cannot_run_is_not_a_verdict(day):
    root, _, old = day
    new = _export(root, firewall=lambda *a: (None, ["validator_not_found"]))
    assert set(new["game_status"].values()) == {"unverified"}
    assert sorted(_tags(_merge(old, new))) == [B, A]


def _tracking(root, tag):
    (root / f"{DAY} NBA Analysis").mkdir(exist_ok=True)
    (root / "ledger").mkdir(exist_ok=True)
    (root / "ledger" / f"{DAY}.jsonl").write_text(json.dumps({"row_type": "no_prediction", "target_date": DAY, "game_tag": tag}) + "\n")
    return build_tracking([root], root, lambda *a, **kw: (True, []))


@pytest.mark.parametrize("scope, kept", [(None, []), (A, [B])])
def test_written_off_predictions_do_not_come_back(tmp_path, scope, kept):
    def rows(kind):
        return [{"id": f"nba:{d}:{t}:{kind}", "day": d, "game_tag": t} for d, t in (("2026-10-25", A), (DAY, A), (DAY, B))]

    old = {"tracking": {"status": "valid", "records": rows("combo:1"), "featured_records": rows("featured")}}
    merged = _merge(old, {"tracking": _tracking(tmp_path, scope)})["tracking"]
    assert merged["status"] == "valid"
    for field in ("records", "featured_records"):
        assert [r["game_tag"] for r in merged[field] if r["day"] == DAY] == kept, field
        assert [r["game_tag"] for r in merged[field] if r["day"] != DAY] == [A], "其他日子嘅歷史唔受影響"
