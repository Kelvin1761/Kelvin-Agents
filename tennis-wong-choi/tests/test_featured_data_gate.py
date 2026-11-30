"""精選數據完整度門檻（Kelvin 2026-11-30，live）：兩位球員發球 profile 都要「可用」先上精選；舊規則由 shadow 追蹤。"""
import json

import pytest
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
                    pricing_evidence_json TEXT, priced_at TEXT, recorded_at TEXT, is_value INT, result_status TEXT,
                    actual_value REAL)""")
    return conn


def _seed(conn, day, complete):
    conn.execute("INSERT INTO matches VALUES (1, ?, 'SCHEDULED', 'composite', 11, 12)", (f"{day}T10:00:00Z",))
    profiles = {"11": prof(20), "12": prof(20 if complete else 2)}
    conn.execute("""INSERT INTO prop_tracker VALUES (1, 1, ?, 'first_set_winner', 'A', 'A v B', '', '', 1.9, 0.08, 0.1,
                    0.6, 0.6, ?, ?, ?, 1, 'PENDING', NULL)""", (day, ev(profiles), f"{day}T01:00:00Z", f"{day}T01:00:00Z"))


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


# ---- round 2 per Sol：統一規則、畸形證據、shadow 起點、舊規則序列、同日比較 ----

def test_pricing_captures_both_profiles_for_every_match_regardless_of_family(monkeypatch):
    from tennis_wc.model.serve import ServeReturnProfile  # noqa: F401  (existence check)
    from tennis_wc.pricing import props

    seen = []

    class P:
        def __init__(self, pid):
            self.player_id = pid

    def fake_profile(conn, pid, date, surface=None, start_time=None):
        seen.append(pid)
        return P(pid)

    monkeypatch.setattr(props, "serve_return_profile", fake_profile)
    monkeypatch.setattr(props, "asdict", lambda p: {"player_id": p.player_id, "matches": 9})
    monkeypatch.setattr(props, "capture_context", lambda *a, **k: {"profiles": {}})
    meta = {"id": 1, "player_a_id": 11, "player_b_id": 12, "match_date": "2026-12-02", "surface": "Hard",
            "start_time_utc": "x", "a_name": "A", "b_name": "B"}
    m = props._Match(None, meta, [], "now")          # 唔行任何 holds()／定價：profile 照樣入證據
    assert sorted(seen) == [11, 12]
    assert set(m.evidence["profiles"]["serve_return"]) == {"11", "12"}


@pytest.mark.parametrize("bad", [
    {"profiles": []}, {"profiles": {"serve_return": []}}, {"profiles": {"serve_return": {"11": [], "12": {}}}},
    {"profiles": {"serve_return": {"11": {"matches": "x", "serve": {"hold_rate": 0.7}}, "12": {}}}},
    {"profiles": {"serve_return": {"11": {"matches": 9, "serve": []}, "12": {"matches": 9, "serve": {"hold_rate": 1}}}}},
    [], "not json",
])
def test_malformed_evidence_rejects_without_raising(bad):
    value = bad if isinstance(bad, str) else json.dumps(bad)
    assert featured.data_complete(value, (11, 12)) is False


def test_no_data_gate_has_no_rows_before_cutover(monkeypatch):
    monkeypatch.setattr(featured, "meets_formal_profile", lambda *a, **k: True)
    monkeypatch.setattr("tennis_wc.pricing.families.family_for_market", lambda *a, **k: "first_set_winner")
    conn = _db()
    _seed(conn, "2026-11-30", complete=False)
    added = featured_shadow.record(conn, "2026-11-30", "test", now=_now("2026-11-30"))
    assert added["no_data_gate"] == []
    assert featured_shadow.picks_with_results(conn, "no_data_gate") == []
    assert [r["prop_id"] for r in added["cap3"]] == [1]                              # 其他 arm 不受影響


def _row(day, profit, status=None):
    status = status or ("WON" if profit > 0 else "LOST")
    return {"match_date": day, "unit_profit": profit, "result_status": status}


def test_old_rule_series_is_pre_cutover_live_plus_post_cutover_shadow():
    conn = _db()
    featured.ensure_schema(conn)
    featured_shadow.ensure_schema(conn)
    conn.execute("INSERT INTO prop_tracker (id, result_status) VALUES (1,'WON'),(2,'LOST'),(3,'WON'),(4,'WON')")
    for pid, day in ((1, "2026-11-30"), (2, "2026-12-01")):
        conn.execute("""INSERT INTO featured_picks (prop_id, match_id, match_date, rank, run_label, market_key, selection,
                        match_label, start_time_utc, odds, edge, ev, model_prob, featured_at, feed_market_name,
                        feed_selection_name) VALUES (?,?,?,1,'x','k','s','l','t',2.0,0.1,0.1,0.5,'t','','')""",
                     (pid, pid, day))
    for pid, day in ((3, "2026-12-01"), (4, "2026-12-02")):
        conn.execute("""INSERT INTO featured_shadow_picks (arm, prop_id, match_id, match_date, rank, run_label, market_key,
                        selection, start_time_utc, odds, featured_at) VALUES ('no_data_gate',?,?,?,1,'x','k','s','t',2.0,'t')""",
                     (pid, pid, day))
    assert [r["prop_id"] for r in featured_shadow.old_rule_series(conn)] == [1, 3, 4]   # 12-01 live 唔入舊序列
    assert [r["prop_id"] for r in featured_shadow.gated_live_series(conn)] == [2]


def test_gate_comparison_is_same_day_whole_arm_with_day_cluster_bootstrap():
    days = [f"2026-12-{d:02d}" for d in range(1, 31)]
    # live 每日 +1，old 每日 +1 再多一注 -1（淨 0）→ 差 +1/日：門檻有幫助，但注數未夠 600 → 未判
    live = [_row(d, 1.0) for d in days]
    old = [_row(d, 1.0) for d in days] + [_row(d, -1.0) for d in days]
    cmp = featured.gate_comparison(live, old)
    assert cmp["days"] == 30 and cmp["mean_daily_diff"] == pytest.approx(1.0)       # live +1，old +1-1=0
    assert cmp["verdict"] is None and cmp["ci_low"] > 0
    big = [_row(days[i % 30], 1.0) for i in range(featured.GATE_FINAL_VERDICT)]
    assert featured.gate_comparison(big, old)["live_settled"] == featured.GATE_FINAL_VERDICT
    res = featured.gate_comparison(big, [_row(d, 5.0) for d in days])               # live 每日大於 old 嗎？big 約 20/日 > 5
    assert res["verdict"] == "GATE_HELPS"
    res = featured.gate_comparison(big[:600], [_row(d, 40.0) for d in days])        # old 每日 40 > live 20
    assert res["verdict"] == "GATE_HURTS"


def test_gate_comparison_skips_days_with_pending_and_uses_union_of_days():
    live = [_row("2026-12-01", 1.0), {"match_date": "2026-12-02", "unit_profit": None, "result_status": "PENDING"}]
    old = [_row("2026-12-01", -1.0), _row("2026-12-02", 1.0), _row("2026-12-03", 1.0)]
    cmp = featured.gate_comparison(live, old)
    assert cmp["days"] == 2 and cmp["total_diff"] == pytest.approx(2.0 - 1.0)       # 12-01: 1-(-1)=2；12-03: 0-1=-1；12-02 未結算剔走


def test_card_carries_model_edge_notice():
    # Kelvin 2026-12-01：照發精選但加備註
    perf = featured.performance([])
    msg = featured.telegram_message("2026-12-02", [], kind="main", perf=perf)
    assert featured.MODEL_EDGE_NOTICE in msg
