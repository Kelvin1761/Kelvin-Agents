"""I429／K244：NBA 精選卡出嗰刻封存落注價（連同線 Ladbrokes）、停盤／轉線寫原因；失敗唔阻出卡。"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parents[1]))
sys.path.insert(0, str(HERE.parents[2]))

import nba_daily_schedule as schedule  # noqa: E402
from shared_wong_choi import bet_price_seal  # noqa: E402

DAY = "2026-12-29"
TAG = "BOS_LAL"


class Log:
    def __init__(self):
        self.steps = []

    def step(self, name, status, **kw):
        self.steps.append((name, status, kw))


def _record(**extra):
    row = {"id": f"nba:{DAY}:{TAG}:featured", "day": DAY, "game_tag": TAG, "snapshot_id": "snap1",
           "odds": 1.9, "start_time_utc": "2026-12-30T00:30:00Z", "published_at": "2026-12-29T21:00:00+11:00",
           "rule": "nba-featured-ou-v3", "official_source": "new_base", "p_model": 0.6, "p_fair": 0.5, "edge": 0.1,
           "legs": [{"player": "Jayson Tatum", "market": "pts", "side": "under", "ou_line": 24.5}]}
    row.update(extra)
    return row


def _snapshot(tmp_path, ladbrokes=True):
    folder = tmp_path / "snaps" / "snap1"
    folder.mkdir(parents=True)
    (folder / f"Sportsbet_Odds_{TAG}.json").write_text(json.dumps({"extraction_time": "2026-12-29T20:58:00"}))
    if ladbrokes:
        (folder / f"Ladbrokes_Odds_{TAG}.json").write_text(json.dumps({
            "tag": TAG, "target_date": DAY, "captured_at": "2026-12-29T09:59:00+00:00",
            "two_way": {"points": {"Jayson Tatum": {"line": 24.5, "under": {"price": 1.95}, "over": {"price": 1.85}}}}}))
    return folder


def test_card_moment_seals_price_time_second_book_and_model(tmp_path, monkeypatch):
    monkeypatch.setenv("WC_BET_PRICE_SEAL_ROOT", str(tmp_path / "seals"))
    snap = _snapshot(tmp_path)
    log = Log()
    schedule._seal_featured_prices(DAY, snap, [_record(), _record(day="2026-12-28", id="old")], log)
    schedule._seal_featured_prices(DAY, snap, [_record(odds=2.5)], log)        # 更新卡唔覆蓋
    seals, _ = bet_price_seal.load("nba", DAY)
    row = seals[f"nba:{DAY}:{TAG}:featured"]
    assert list(seals) == [f"nba:{DAY}:{TAG}:featured"]
    assert (row["price"], row["source"], row["line"], row["side"]) == (1.9, "sportsbet", 24.5, "under")
    assert row["quoted_at"] == "2026-12-29T20:58:00+11:00"
    assert row["second_quote"] == {"source": "ladbrokes", "price": 1.95, "line": 24.5,
                                   "quoted_at": "2026-12-29T09:59:00+00:00"}
    assert row["model_version"] == "nba-featured-ou-v3/new_base" and row["prob"] == 0.6
    assert row["candidates"][0]["player"] == "Jayson Tatum"
    assert [s[1] for s in log.steps] == ["ok", "ok"] and log.steps[1][2]["kept"] == 1


def test_no_ladbrokes_writes_reason(tmp_path, monkeypatch):
    monkeypatch.setenv("WC_BET_PRICE_SEAL_ROOT", str(tmp_path / "seals"))
    schedule._seal_featured_prices(DAY, _snapshot(tmp_path, ladbrokes=False), [_record()], Log())
    row = bet_price_seal.load("nba", DAY)[0][f"nba:{DAY}:{TAG}:featured"]
    assert "missing" in row["second_quote"]


def test_seal_failure_only_logs(tmp_path, monkeypatch):
    monkeypatch.setenv("WC_BET_PRICE_SEAL_ROOT", str(tmp_path / "seals"))
    log = Log()
    schedule._seal_featured_prices(DAY, tmp_path / "missing", [_record()], log)   # 冇 Sportsbet 檔
    assert log.steps[0][:2] == ("bet_price_seal", "failed")
    assert bet_price_seal.load("nba", DAY) == ({}, [])


def test_withdrawn_and_line_moved_are_noted_once_with_reason(tmp_path, monkeypatch):
    monkeypatch.setenv("WC_BET_PRICE_SEAL_ROOT", str(tmp_path / "seals"))
    folder = tmp_path / "day"
    folder.mkdir()
    def state(*statuses):
        (folder / "Featured_Availability.json").write_text(json.dumps({TAG: {"pick": [], "checks": [
            {"at": f"2026-12-29T2{i}:00:00+11:00", "status": s} for i, s in enumerate(statuses)]}}))
    rows = [_record()]
    state("open")
    schedule._note_featured_changes(DAY, folder, rows, Log())
    state("open", "line_moved")
    schedule._note_featured_changes(DAY, folder, rows, Log())
    schedule._note_featured_changes(DAY, folder, rows, Log())             # 同一次檢查唔重覆寫
    state("open", "line_moved", "line_moved")
    schedule._note_featured_changes(DAY, folder, rows, Log())             # 狀態冇轉唔寫
    state("open", "line_moved", "line_moved", "withdrawn")
    schedule._note_featured_changes(DAY, folder, rows, Log())
    notes = bet_price_seal.load("nba", DAY)[1]
    assert [n["kind"] for n in notes] == ["line_moved", "withdrawn"]
    assert all(n["reason"] and n["bet_id"] == f"nba:{DAY}:{TAG}:featured" for n in notes)
