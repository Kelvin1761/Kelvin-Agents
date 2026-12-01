"""精選數據完整度門檻（Kelvin 2026-11-30，live）：兩位球員發球 profile 都要「可用」先上精選；舊規則由 shadow 追蹤。"""
import json
import sqlite3
from datetime import datetime, timezone

from tennis_wc.model.serve import MIN_SAMPLES
from tennis_wc.select import featured, featured_shadow


def ev(profiles):
    return json.dumps({"version": 1, "source_quality": 0.9, "profiles": {"serve_return": profiles}})


def prof(matches, hold=0.75):
    return {"matches": matches, "serve": {"hold_rate": hold}, "returning": {}}


def test_data_complete_needs_both_players_usable():
    full = ev({"11": prof(MIN_SAMPLES), "12": prof(20)})
    assert featured.data_complete(full, (11, 12))
    assert not featured.data_complete(ev({"11": prof(MIN_SAMPLES - 1), "12": prof(20)}), (11, 12))
    assert not featured.data_complete(ev({"11": prof(20)}), (11, 12))                    # 冇對手 profile
    assert not featured.data_complete(ev({"11": prof(20), "12": prof(20, hold=None)}), (11, 12))
    assert not featured.data_complete(None, (11, 12))
    assert not featured.data_complete(full, (11, None))


def _db():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("""CREATE TABLE matches (id INTEGER PRIMARY KEY, start_time_utc TEXT, fixture_status TEXT,
                    source_provider TEXT, player_a_id INT, player_b_id INT)""")
    conn.execute("""CREATE TABLE prop_tracker (id INTEGER PRIMARY KEY, match_id INT, match_date TEXT, market_key TEXT,
                    selection TEXT, match_label TEXT, feed_market_name TEXT, feed_selection_name TEXT,
                    decimal_odds REAL, edge REAL, ev REAL, model_prob_raw REAL, blended_prob REAL,
                    pricing_evidence_json TEXT, priced_at TEXT, recorded_at TEXT, is_value INT, result_status TEXT)""")
    return conn


def _seed(conn, day, complete):
    conn.execute("INSERT INTO matches VALUES (1, ?, 'SCHEDULED', 'composite', 11, 12)", (f"{day}T10:00:00Z",))
    profiles = {"11": prof(20), "12": prof(20 if complete else 2)}
    conn.execute("""INSERT INTO prop_tracker VALUES (1, 1, ?, 'first_set_winner', 'A', 'A v B', '', '', 1.9, 0.08, 0.1,
                    0.6, 0.6, ?, ?, ?, 1, 'PENDING')""", (day, ev(profiles), f"{day}T01:00:00Z", f"{day}T01:00:00Z"))


def _now(day):
    return datetime.fromisoformat(f"{day}T02:00:00+00:00").astimezone(timezone.utc)


def test_live_gate_drops_incomplete_but_shadow_keeps_old_rule(monkeypatch):
    monkeypatch.setattr(featured, "meets_formal_profile", lambda *a, **k: True)
    monkeypatch.setattr("tennis_wc.pricing.families.family_for_market", lambda *a, **k: "first_set_winner")
    day = "2026-12-02"
    conn = _db()
    _seed(conn, day, complete=False)
    assert featured.candidates(conn, day, _now(day)) == []                          # live：唔齊唔上
    old = featured.candidates(conn, day, _now(day), require_complete=False)          # 舊規則照揀
    assert [c.prop_id for c in old] == [1]
    added = featured_shadow.record(conn, day, "test", now=_now(day))
    assert [r["prop_id"] for r in added["no_data_gate"]] == [1]


def test_gate_off_before_cutover_and_complete_passes(monkeypatch):
    monkeypatch.setattr(featured, "meets_formal_profile", lambda *a, **k: True)
    monkeypatch.setattr("tennis_wc.pricing.families.family_for_market", lambda *a, **k: "first_set_winner")
    conn = _db()
    _seed(conn, "2026-11-29", complete=False)                                        # 切換日之前：重播唔受影響
    assert [c.prop_id for c in featured.candidates(conn, "2026-11-29", _now("2026-11-29"))] == [1]
    conn2 = _db()
    _seed(conn2, "2026-12-02", complete=True)
    assert [c.prop_id for c in featured.candidates(conn2, "2026-12-02", _now("2026-12-02"))] == [1]


def test_card_carries_model_edge_notice():
    # Kelvin 2026-12-01：照發精選但加備註
    perf = featured.performance([])
    msg = featured.telegram_message("2026-12-02", [], kind="main", perf=perf)
    assert featured.MODEL_EDGE_NOTICE in msg
