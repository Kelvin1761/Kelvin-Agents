"""I429／K244：NBA 精選卡出嗰刻封存落注價（連同線 Ladbrokes）、停盤／轉線寫原因；失敗唔阻出卡。"""
import json
import sys
from pathlib import Path

import pytest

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


def _ladbrokes(day_folder, tag=TAG):
    """Ladbrokes 檔正式寫喺當日主目錄（create_prediction_snapshot 唔抄入快照）。"""
    (day_folder / f"Ladbrokes_Odds_{tag}.json").write_text(json.dumps({
        "tag": tag, "target_date": DAY, "captured_at": "2026-12-29T09:59:00+00:00",
        "two_way": {"points": {"Jayson Tatum": {"line": 24.5, "under": {"price": 1.95}, "over": {"price": 1.85}}}}}))


def _snapshot(tmp_path, ladbrokes=True, snapshot_id="snap1", tags=(TAG,)):
    """→ `<root>/<DAY> NBA Analysis/_prediction_snapshots/<snapshot_id>`（同正式目錄一樣）。"""
    folder = tmp_path / f"{DAY} NBA Analysis" / "_prediction_snapshots" / snapshot_id
    folder.mkdir(parents=True)
    for tag in tags:
        (folder / f"Sportsbet_Odds_{tag}.json").write_text(json.dumps({"extraction_time": "2026-12-29T20:58:00"}))
    if ladbrokes:
        _ladbrokes(folder.parent.parent)
    return folder


@pytest.fixture(autouse=True)
def _no_real_roots(monkeypatch):
    monkeypatch.setattr(schedule, "_featured_snapshot_roots", lambda: [])


def test_card_moment_seals_price_time_second_book_and_model(tmp_path, monkeypatch):
    monkeypatch.setenv("WC_BET_PRICE_SEAL_ROOT", str(tmp_path / "seals"))
    snap = _snapshot(tmp_path)
    assert not (snap / f"Ladbrokes_Odds_{TAG}.json").exists()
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


def test_one_bad_bet_does_not_drop_the_rest(tmp_path, monkeypatch):
    monkeypatch.setenv("WC_BET_PRICE_SEAL_ROOT", str(tmp_path / "seals"))
    snap = _snapshot(tmp_path)
    log = Log()
    bad = _record(id="bad", game_tag="MIA_NYK")                      # 快照冇呢場 Sportsbet 檔
    schedule._seal_featured_prices(DAY, snap, [bad, _record()], log)
    seals, _ = bet_price_seal.load("nba", DAY)
    assert list(seals) == [f"nba:{DAY}:{TAG}:featured"]
    assert log.steps[0][1] == "partial" and "bad" in log.steps[0][2]["errors"][0]


def test_first_publication_snapshot_found_across_roots(tmp_path, monkeypatch):
    monkeypatch.setenv("WC_BET_PRICE_SEAL_ROOT", str(tmp_path / "seals"))
    today = _snapshot(tmp_path / "runtime", ladbrokes=False, snapshot_id="snap2")
    _snapshot(tmp_path / "archive", snapshot_id="snap1")              # 首次發佈喺另一個 root
    monkeypatch.setattr(schedule, "_featured_snapshot_roots", lambda: [tmp_path / "runtime", tmp_path / "archive"])
    log = Log()
    schedule._seal_featured_prices(DAY, today, [_record()], log)
    row = bet_price_seal.load("nba", DAY)[0][f"nba:{DAY}:{TAG}:featured"]
    assert row["quoted_at"] == "2026-12-29T20:58:00+11:00" and row["second_quote"]["price"] == 1.95
    assert log.steps[0][1] == "ok"


def test_partial_card_keeps_second_book_pending_then_fills_once(tmp_path, monkeypatch):
    """partial 出卡 Ladbrokes 未抓完：唔准永久封 missing；完整 pregame 補一次，已有價唔覆寫。"""
    monkeypatch.setenv("WC_BET_PRICE_SEAL_ROOT", str(tmp_path / "seals"))
    snap = _snapshot(tmp_path, ladbrokes=False)
    bet_id = f"nba:{DAY}:{TAG}:featured"
    schedule._seal_featured_prices(DAY, snap, [_record()], Log(), second_final=False)
    row = bet_price_seal.load("nba", DAY)[0][bet_id]
    assert row["second_quote"].get("pending") is True
    _ladbrokes(snap.parent.parent)
    log = Log()
    schedule._seal_featured_prices(DAY, snap, [_record(odds=2.5)], log)
    row = bet_price_seal.load("nba", DAY)[0][bet_id]
    assert row["price"] == 1.9                                        # 落注價照封存嗰刻
    assert row["second_quote"] == {"source": "ladbrokes", "price": 1.95, "line": 24.5,
                                   "quoted_at": "2026-12-29T09:59:00+00:00"}
    assert log.steps[0][2]["supplemented"] == 1
    assert bet_price_seal.supplement_second("nba", DAY, bet_id, {"missing": "後來冇咗"}) is False
    assert bet_price_seal.load("nba", DAY)[0][bet_id]["second_quote"]["price"] == 1.95


def test_sealed_price_is_never_supplemented(tmp_path, monkeypatch):
    monkeypatch.setenv("WC_BET_PRICE_SEAL_ROOT", str(tmp_path / "seals"))
    snap = _snapshot(tmp_path)
    bet_id = f"nba:{DAY}:{TAG}:featured"
    schedule._seal_featured_prices(DAY, snap, [_record()], Log())
    assert bet_price_seal.supplement_second("nba", DAY, bet_id, {"source": "ladbrokes", "price": 3.0,
                                                                 "quoted_at": "2026-12-29T10:00:00+00:00"}) is False
    assert bet_price_seal.load("nba", DAY)[0][bet_id]["second_quote"]["price"] == 1.95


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


def test_diagnostic_log_failure_does_not_escape(tmp_path, monkeypatch):
    class BrokenLog:
        def step(self, *args, **kwargs):
            raise OSError('disk full')
    monkeypatch.setenv('WC_BET_PRICE_SEAL_ROOT', str(tmp_path / 'seals'))
    schedule._seal_featured_prices(DAY, _snapshot(tmp_path), [_record()], BrokenLog())
    schedule._note_featured_changes(DAY, tmp_path, [], BrokenLog())


def test_failed_side_slips_and_missing_second_stay_pending(tmp_path, monkeypatch):
    class Failed:
        def poll(self): return 1
    assert not schedule._side_slips_done(Failed())
    monkeypatch.setenv('WC_BET_PRICE_SEAL_ROOT', str(tmp_path / 'seals'))
    snap = _snapshot(tmp_path, ladbrokes=False)
    schedule._seal_featured_prices(DAY, snap, [_record()], Log(), second_final=True)
    assert bet_price_seal.load('nba', DAY)[0][_record()['id']]['second_quote'].get('pending')


def test_failed_transition_note_is_recovered_on_retry(tmp_path, monkeypatch):
    monkeypatch.setenv('WC_BET_PRICE_SEAL_ROOT', str(tmp_path / 'seals'))
    folder = tmp_path / 'day'
    folder.mkdir()
    (folder / 'Featured_Availability.json').write_text(json.dumps({TAG: {'checks': [
        {'at': '2026-12-29T20:00:00+11:00', 'status': 'line_moved'},
        {'at': '2026-12-29T20:05:00+11:00', 'status': 'line_moved'}]}}))
    schedule._note_featured_changes(DAY, folder, [_record()], Log())
    schedule._note_featured_changes(DAY, folder, [_record()], Log())
    notes = bet_price_seal.load('nba', DAY)[1]
    assert len(notes) == 1 and notes[0]['at'].startswith('2026-12-29T20:00:00')
