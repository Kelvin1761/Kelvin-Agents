"""I429／K244：網球精選凍結嗰刻封存落注價；15 分鐘班喺開賽前最後 15 分鐘補一次 Sportsbet 價。"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from test_preclose_and_degradations import START, _fake_page, _featured, _match, db  # noqa: F401

SKILLS = Path(__file__).resolve().parents[2] / ".agents" / "skills"
if str(SKILLS) not in sys.path:
    sys.path.append(str(SKILLS))

from shared_wong_choi import bet_price_seal  # noqa: E402

UTC = timezone.utc


def _added(priced_at="2026-08-11T09:00:00Z"):
    return [{"prop_id": 1, "match_id": 7, "match_date": "2026-08-11", "run_id": "r1", "match_label": "A vs B",
             "market_key": "win_a_set", "feed_market_name": "To Win At Least One Set", "feed_selection_name": "Sel 1",
             "start_time_utc": START, "odds": 2.0, "model_prob": 0.55, "rule": "k253-v2",
             "frozen_evidence_json": json.dumps({"prop": {"priced_at": priced_at, "feed_line": None,
                                                          "side": "yes", "market_prob_fair": 0.48}})}]


POOL = [SimpleNamespace(prop_id=i, match_id=7, market_key="win_a_set", selection="Yes", odds=2.0,
                        edge=0.05, ev=0.1, model_prob=0.55) for i in (1, 2)]


def test_featured_freeze_seals_price_time_model_and_pool(tmp_path, monkeypatch):
    from tennis_wc.publish import telegram

    monkeypatch.setenv("WC_BET_PRICE_SEAL_ROOT", str(tmp_path))
    telegram._seal_prices("2026-08-11", _added(), POOL, datetime(2026, 8, 11, 9, 5, tzinfo=UTC))
    row = bet_price_seal.load("tennis", "2026-08-11")[0]["tennis:1"]
    assert (row["price"], row["source"], row["model_version"], row["prob"]) == (2.0, "sportsbet", "k253-v2", 0.55)
    assert row["quoted_at"] == "2026-08-11T09:00:00+00:00" and row["sealed_at"] == "2026-08-11T09:05:00+00:00"
    assert row["start"] == "2026-08-11T12:00:00+00:00" and len(row["candidates"]) == 2
    assert "missing" in row["second_quote"]
    assert row["ref"]["feed_selection_name"] == "Sel 1"


def test_featured_seal_failure_never_raises(tmp_path, monkeypatch):
    from tennis_wc.publish import telegram

    monkeypatch.setenv("WC_BET_PRICE_SEAL_ROOT", str(tmp_path))
    telegram._seal_prices("2026-08-11", _added(priced_at="2026-08-11T09:00:00"), POOL,  # 冇時區 → 拒收
                          datetime(2026, 8, 11, 9, 5, tzinfo=UTC))
    telegram._seal_prices("2026-08-11", [], POOL, datetime(2026, 8, 11, 9, 5, tzinfo=UTC))
    assert bet_price_seal.load("tennis", "2026-08-11") == ({}, [])


def test_late_window_adds_one_capture_in_last_15_minutes(db, monkeypatch):  # noqa: F811
    from tennis_wc.sources import ingest_odds

    _match(db, 7)                                     # 12:00Z 開賽，有精選
    _featured(db, 7)
    db.commit()
    monkeypatch.setattr(ingest_odds, "_latest_sportsbet_event_refs", lambda d: [
        {"match_id": 7, "event_id": "E7", "event_url": "https://x/e7"}])
    fetched = []

    def fetcher(at):
        def fetch(ref, match_id):
            fetched.append(at)
            return ingest_odds._store_preclose_event(_fake_page(match_id, 1.85, at), match_id, "sportsbet_scrape", 0)
        return fetch

    def tick(hh, mm, **kw):
        at = f"2026-08-11T{hh:02d}:{mm:02d}:00Z"
        return ingest_odds.refresh_pre_start_markets("2026-08-11", now=datetime(2026, 8, 11, hh, mm, tzinfo=UTC),
                                                     fetcher=fetcher(at), sleeper=lambda s: None, **kw)

    late = {"lead_min_minutes": 0, "lead_max_minutes": 15}
    assert tick(11, 0)["refreshed"] == 1                   # 30 分鐘班：開賽前 60 分鐘
    assert tick(11, 40, **late)["candidates"] == 0         # 開賽前 20 分鐘唔係尾段
    assert tick(11, 52, **late)["refreshed"] == 1          # 開賽前 8 分鐘補一次（早前嗰次唔擋）
    again = tick(11, 58, **late)
    assert again["already_captured"] == 1 and again["refreshed"] == 0
    assert tick(12, 0, **late)["candidates"] == 0          # 開咗賽唔抓
    assert fetched == ["2026-08-11T11:00:00Z", "2026-08-11T11:52:00Z"]


def test_betfair_tick_late_step_reuses_preclose_and_can_be_disabled(monkeypatch):
    from scripts import tennis_betfair_tick as tick
    from tennis_wc.sources import ingest_odds

    calls = []
    monkeypatch.setattr(ingest_odds, "refresh_pre_start_markets",
                        lambda d, **kw: calls.append((d, kw)) or {"refreshed": 1, "failed": 0})
    out = tick.late_sportsbet("2026-10-14")
    assert [d for d, _ in calls] == ["2026-10-14", "2026-10-15"] and out["refreshed"] == 2
    assert all((kw["lead_min_minutes"], kw["lead_max_minutes"], kw["max_events"]) == (0, 15, 8) for _, kw in calls)
    monkeypatch.setenv("TENNIS_PRECLOSE_DISABLED", "1")
    assert tick.late_sportsbet("2026-10-14", refresh=lambda d: 1 / 0) == {"skipped": "TENNIS_PRECLOSE_DISABLED"}


def _fake_refresh(per_date):
    """模擬 refresh_pre_start_markets：每個賽日有 per_date 場要抓，照 max_events 截、經 fetcher／sleeper。"""
    def refresh(match_date, *, max_events, fetcher, sleeper, **_kw):
        refreshed = failed = 0
        for i in range(min(per_date, max_events)):
            if i:
                sleeper(3.0)
            try:
                fetcher(f"{match_date}-{i}", i)
                refreshed += 1
            except Exception:  # noqa: BLE001
                failed += 1
        return {"refreshed": refreshed, "failed": failed}
    return refresh


def test_late_sportsbet_caps_events_per_round(monkeypatch):
    from scripts import tennis_betfair_tick as tick
    from tennis_wc.sources import ingest_odds

    fetched = []
    monkeypatch.setattr(ingest_odds, "refresh_pre_start_markets", _fake_refresh(6))
    monkeypatch.setattr(ingest_odds, "ingest_event_odds", lambda ref, mid, preclose: fetched.append(ref) or 1)
    out = tick.late_sportsbet("2026-10-14", sleep=lambda s: None)
    assert len(fetched) == tick.LATE_MAX_EVENTS == 8 and out["refreshed"] == 8   # 今日 6 場＋聽日只准 2 場


def test_late_sportsbet_stops_starting_new_fetches_after_wall_clock_budget(monkeypatch):
    from scripts import tennis_betfair_tick as tick
    from tennis_wc.sources import ingest_odds

    now = [0.0]
    fetched = []

    def fetch(ref, mid, preclose):
        fetched.append(ref)
        now[0] += 70.0                                   # 每場慢 70 秒
        return 1

    monkeypatch.setattr(ingest_odds, "refresh_pre_start_markets", _fake_refresh(6))
    monkeypatch.setattr(ingest_odds, "ingest_event_odds", fetch)
    out = tick.late_sportsbet("2026-10-14", clock=lambda: now[0], sleep=lambda s: None)
    assert len(fetched) == 2 and out["refreshed"] == 2       # 0 秒、70 秒開始；140 秒已超 120 秒唔再開
    assert out["dates"][1]["skipped"] == "late_sportsbet_budget_exhausted"


def test_late_sportsbet_skips_when_preclose_holds_the_lock(tmp_path, monkeypatch):
    import fcntl

    from scripts import tennis_betfair_tick as tick

    lock = tmp_path / "tennis_preclose_refresh.lock"
    monkeypatch.setattr(tick, "PRECLOSE_LOCK", lock)
    with lock.open("w") as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert tick.late_sportsbet_locked("2026-10-14", refresh=lambda d: 1 / 0) == {"skipped": "preclose_lock_busy"}
    out = tick.late_sportsbet_locked("2026-10-14", refresh=lambda d: {"refreshed": 1, "failed": 0})
    assert out["refreshed"] == 2


def test_betfair_heartbeat_written_and_lock_released_before_sportsbet(tmp_path, monkeypatch):
    import contextlib
    import fcntl

    from scripts import tennis_betfair_tick as tick
    from tennis_wc.store import db as store_db

    monkeypatch.delenv("TENNIS_BETFAIR_DISABLED", raising=False)
    monkeypatch.setattr(tick, "LOG_DIR", tmp_path)
    monkeypatch.setattr(tick, "LOG_PATH", tmp_path / "tennis_betfair_tick.log")
    monkeypatch.setattr(tick, "OWN_LOCK", tmp_path / "tennis_betfair_tick.lock")
    monkeypatch.setattr(tick, "PRECLOSE_LOCK", tmp_path / "tennis_preclose_refresh.lock")
    monkeypatch.setattr(tick, "disk_headroom", lambda: {"ok": True})
    monkeypatch.setattr(tick, "run_tick", lambda conn: {"betfair": {"markets": 1}})
    monkeypatch.setattr(store_db, "get_connection", lambda: contextlib.nullcontext(object()))
    seen = {}

    def late(today, **kw):
        seen["heartbeat"] = "betfair tick" in tick.LOG_PATH.read_text(encoding="utf-8")
        with tick.OWN_LOCK.open("w") as again:           # Betfair 鎖已放：下一輪 tick 唔會撞
            fcntl.flock(again, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return {"refreshed": 0}

    monkeypatch.setattr(tick, "late_sportsbet", late)
    assert tick.main([]) == 0
    assert seen == {"heartbeat": True}
    assert "late sportsbet" in tick.LOG_PATH.read_text(encoding="utf-8")
