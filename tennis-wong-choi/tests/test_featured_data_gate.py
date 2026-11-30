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


def _insert_live(conn, pid, day, featured_at="2026-12-01T00:00:00Z"):
    conn.execute("""INSERT INTO featured_picks (prop_id, match_id, match_date, rank, run_label, market_key, selection,
                    match_label, start_time_utc, odds, edge, ev, model_prob, featured_at, feed_market_name,
                    feed_selection_name) VALUES (?,?,?,1,'x','k','s','l','t',2.0,0.1,0.1,0.5,?,'','')""",
                 (pid, pid, day, featured_at))


def _insert_shadow(conn, pid, day, featured_at="2026-12-01T00:00:00Z"):
    conn.execute("""INSERT INTO featured_shadow_picks (arm, prop_id, match_id, match_date, rank, run_label, market_key,
                    selection, start_time_utc, odds, featured_at) VALUES ('no_data_gate',?,?,?,1,'x','k','s','t',2.0,?)""",
                 (pid, pid, day, featured_at))


def _schemas(conn):
    featured.ensure_schema(conn)
    featured_shadow.ensure_schema(conn)


def _run(conn, day, label="21:00", live=True, shadow=True):
    if live:
        conn.execute("INSERT OR IGNORE INTO featured_run_log VALUES (?,?,?)", (day, label, f"{day}T00:00:00Z"))
    if shadow:
        conn.execute("INSERT OR IGNORE INTO featured_shadow_runs VALUES ('no_data_gate',?,?,?)",
                     (day, label, f"{day}T00:00:00Z"))


def test_old_rule_series_only_verifiable_old_rule_records():
    """切換前 live ＋ 過渡日喺 gate arm 出現之前凍結嘅 live ＋ 非過渡日 no_data_gate；過渡日 shadow 唔入。"""
    conn = _db()
    _schemas(conn)
    conn.execute("INSERT INTO prop_tracker (id, result_status) VALUES (1,'WON'),(2,'LOST'),(3,'WON'),(4,'WON'),(5,'WON'),(6,'WON')")
    _insert_live(conn, 1, "2026-11-30", "2026-11-29T10:00:00Z")
    _insert_live(conn, 2, "2026-12-01", "2026-11-30T10:37:00Z")        # 過渡日、gate arm 之前凍結 → 入
    _insert_live(conn, 5, "2026-12-01", "2026-11-30T13:00:00Z")        # 過渡日、gate arm 之後凍結（門檻已上線）→ 唔入
    _insert_shadow(conn, 3, "2026-12-01", "2026-11-30T12:41:00Z")      # 過渡日 shadow（gate arm 第一次出現）→ 唔入
    _insert_shadow(conn, 4, "2026-12-02", "2026-12-01T10:00:00Z")
    _insert_live(conn, 6, "2026-12-02", "2026-12-01T10:00:00Z")
    assert [r["prop_id"] for r in featured_shadow.old_rule_series(conn)] == [1, 2, 4]


def test_transition_day_live_not_verifiable_without_gate_arm_evidence():
    conn = _db()
    _schemas(conn)
    conn.execute("INSERT INTO prop_tracker (id, result_status) VALUES (1,'WON')")
    _insert_live(conn, 1, "2026-12-01", "2026-11-30T10:37:00Z")
    assert featured_shadow.old_rule_series(conn) == []                                # 冇 gate arm 證據 → 核實唔到 → 唔入


def _row(day, profit, status=None):
    status = status or ("WON" if profit > 0 else "LOST")
    return {"match_date": day, "unit_profit": profit, "result_status": status}


def test_gate_comparison_is_same_day_whole_arm_with_day_cluster_bootstrap():
    days = [f"2026-12-{d:02d}" for d in range(2, 31)]
    live = [_row(d, 1.0) for d in days]
    old = [_row(d, 1.0) for d in days] + [_row(d, -1.0) for d in days]
    cmp = featured.gate_comparison(live, old, days)
    assert cmp["days"] == 29 and cmp["mean_daily_diff"] == pytest.approx(1.0)
    assert cmp["verdict"] is None and cmp["ci_low"] > 0
    big = [_row(days[i % 29], 1.0) for i in range(featured.GATE_FINAL_VERDICT)]
    assert featured.gate_comparison(big, old, days)["live_settled"] == featured.GATE_FINAL_VERDICT
    assert featured.gate_comparison(big, [_row(d, 5.0) for d in days], days)["verdict"] == "GATE_HELPS"
    assert featured.gate_comparison(big, [_row(d, 40.0) for d in days], days)["verdict"] == "GATE_HURTS"


def test_gate_comparison_skips_pending_days_and_unpaired_and_transition_days():
    live = [_row("2026-12-02", 1.0), {"match_date": "2026-12-03", "unit_profit": None, "result_status": "PENDING"},
            _row("2026-12-04", 1.0), _row("2026-12-01", 1.0)]
    old = [_row("2026-12-02", -1.0), _row("2026-12-03", 1.0), _row("2026-12-04", 1.0), _row("2026-12-05", 1.0)]
    cmp = featured.gate_comparison(live, old, ["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04"])
    # 12-01 過渡日剔走；12-05 冇配對剔走；12-03 live 未結算剔走；12-02: 1-(-1)=2；12-04: 1-1=0
    assert cmp["paired_days"] == 3 and cmp["days"] == 2 and cmp["total_diff"] == pytest.approx(2.0)
    assert cmp["live_settled"] == 2


def test_600_live_60_days_zero_shadow_records_is_not_judged():
    """Sol 重現：600 注 live、60 日、shadow 冇紀錄 → 唔准判 GATE_HELPS。"""
    conn = _db()
    _schemas(conn)
    days = [f"2026-12-{d:02d}" for d in range(2, 31)] + [f"2027-01-{d:02d}" for d in range(1, 32)]  # 60 日
    assert len(days) == 60
    pid = 0
    for day in days:
        _run(conn, day, shadow=False)                                                  # live 跑咗，shadow 冇跑／冇紀錄
        for _ in range(10):
            pid += 1
            conn.execute("INSERT INTO prop_tracker (id, result_status) VALUES (?, 'WON')", (pid,))
            _insert_live(conn, pid, day)
    assert pid == 600
    inp = featured_shadow.gate_inputs(conn)
    assert inp["paired_days"] == [] and inp["live"] == []
    cmp = featured_shadow.gate_comparison(conn)
    assert cmp["verdict"] is None and cmp["live_settled"] == 0
    assert featured.performance(featured_shadow.gated_live_series(conn))["settled"] == 0


def test_600_live_with_shadow_run_markers_but_zero_picks_is_judged_as_zero_days():
    """對照：shadow 有 run log、零注 = 真零注；同一批 live 600 注先可以判（GATE_HELPS）。"""
    conn = _db()
    _schemas(conn)
    days = [f"2026-12-{d:02d}" for d in range(2, 31)] + [f"2027-01-{d:02d}" for d in range(1, 32)]
    pid = 0
    for day in days:
        _run(conn, day)
        for _ in range(10):
            pid += 1
            conn.execute("INSERT INTO prop_tracker (id, result_status) VALUES (?, 'WON')", (pid,))
            _insert_live(conn, pid, day)
    cmp = featured_shadow.gate_comparison(conn)
    assert cmp["live_settled"] == 600 and cmp["paired_days"] == 60 and cmp["verdict"] == "GATE_HELPS"


def test_zero_pick_pass_with_run_log_counts_as_paired_zero_day():
    """shadow 跑完零注 = 有紀錄（日盈虧 0）；同「冇紀錄」唔同。"""
    conn = _db()
    _schemas(conn)
    conn.execute("INSERT INTO prop_tracker (id, result_status) VALUES (1,'WON')")
    _insert_live(conn, 1, "2026-12-02")
    _run(conn, "2026-12-02")                                    # 兩邊都跑過，shadow 零注
    _run(conn, "2026-12-03", shadow=False)                      # live 跑過、shadow 冇紀錄
    _run(conn, "2026-12-04", label="21:00")
    _run(conn, "2026-12-04", label="23:00", shadow=False)       # shadow 少咗一個 pass → 唔算完整配對
    assert featured_shadow.paired_days(conn) == ["2026-12-02"]
    cmp = featured_shadow.gate_comparison(conn)
    assert cmp["days"] == 1 and cmp["total_diff"] == pytest.approx(1.0) and cmp["live_settled"] == 1


def test_record_writes_run_markers_even_with_zero_picks():
    conn = _db()
    featured.record(conn, "2026-12-02", "21:00", now=_now("2026-12-02"))
    featured_shadow.record(conn, "2026-12-02", "21:00", now=_now("2026-12-02"))
    assert featured_shadow.paired_days(conn) == ["2026-12-02"]
    featured.record(conn, "2026-12-01", "21:00", now=_now("2026-12-01"))
    featured_shadow.record(conn, "2026-12-01", "21:00", now=_now("2026-12-01"))
    assert "2026-12-01" not in featured_shadow.paired_days(conn)                       # 過渡日剔走


def test_gate_inputs_is_read_only():
    conn = _db()
    conn.execute("PRAGMA query_only = ON")
    assert featured_shadow.gate_inputs(conn) == {"paired_days": [], "live": [], "shadow": []}


def test_nested_profile_garbage_with_valid_wrapper_only_rejects_candidate():
    """version:1 證據包好，巢狀值畸形（1e999、list、NaN、bool）→ False，唔拋錯。"""
    def mk(a, b):
        return json.dumps({"version": 1, "source_quality": 0.9, "profiles": {"serve_return": {"11": a, "12": b}}})

    good = prof(20)
    for bad in ({"matches": 1e999, "serve": {"hold_rate": 0.7}},
                {"matches": 20, "serve": {"hold_rate": 1e999}},
                {"matches": 20, "serve": {"hold_rate": []}},
                {"matches": [20], "serve": {"hold_rate": 0.7}},
                {"matches": True, "serve": {"hold_rate": 0.7}},
                {"matches": 20, "serve": {"hold_rate": 1.5}}):
        assert featured.data_complete(mk(bad, good), (11, 12)) is False
    nan = ('{"version": 1, "profiles": {"serve_return": {"11": {"matches": NaN, "serve": {"hold_rate": 0.7}}, '
           '"12": {"matches": 9, "serve": {"hold_rate": 0.7}}}}}')
    assert featured.data_complete(nan, (11, 12)) is False
    assert featured.data_complete(mk(good, good), (11, 12)) is True


def test_display_verdict_prefers_frozen_state():
    perf = {"settled": 260, "ci_low": 0.01, "ci_high": 0.2}                           # 即時重算 = ELIGIBLE
    assert featured.forward_verdict(perf) == "ELIGIBLE_FOR_RELEASE_REVIEW"
    state = {"250": {"verdict": "CONTINUE_TO_600", "settled": 250}}
    assert featured.display_verdict(perf, state) == "CONTINUE_TO_600"                 # 已凍結 → 用 state
    assert featured.display_verdict(perf, {}) == "ELIGIBLE_FOR_RELEASE_REVIEW"       # 未凍結 → 即時
    big = dict(perf, settled=610)
    assert featured.display_verdict(big, state) == "ELIGIBLE_FOR_RELEASE_REVIEW"     # >=600 但 600 未凍結 → 唔用 250
    assert featured.display_verdict(big, dict(state, **{"600": {"verdict": "NOT_PROVEN"}})) == "NOT_PROVEN"
    assert featured.display_verdict({"settled": 100, "ci_low": None, "ci_high": None}, state) is None


def test_card_shows_frozen_verdict_not_fresh_recompute():
    perf = {"picks": 260, "settled": 260, "wins": 130, "pending": 0, "pnl": 5.0, "roi": 0.05,
            "ci_low": 0.01, "ci_high": 0.2}
    state = {"250": {"verdict": "CONTINUE_TO_600", "settled": 250}}
    msg = featured.telegram_message("2026-12-02", [], kind="main", perf=perf, state=state)
    assert "CONTINUE_TO_600" in msg and "ELIGIBLE_FOR_RELEASE_REVIEW" not in msg
    assert featured.MODEL_EDGE_NOTICE in msg


def test_card_carries_model_edge_notice():
    # Kelvin 2026-12-01：照發精選但加備註
    perf = featured.performance([])
    msg = featured.telegram_message("2026-12-02", [], kind="main", perf=perf)
    assert featured.MODEL_EDGE_NOTICE in msg
