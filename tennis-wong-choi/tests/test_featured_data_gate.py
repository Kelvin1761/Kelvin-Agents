"""精選數據完整度門檻（Kelvin 2026-11-30，live）：兩位球員發球 profile 都要「可用」先上精選；舊規則由 shadow 追蹤。"""
import json

import pytest
import sqlite3
from datetime import datetime, timezone

from dataclasses import asdict, replace

from tennis_wc.model.serve import MIN_SAMPLES, ServeReturnProfile, profile_dict_usable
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
                    source_provider TEXT, player_a_id INT, player_b_id INT, match_date TEXT)""")
    conn.execute("""CREATE TABLE prop_tracker (id INTEGER PRIMARY KEY, match_id INT, match_date TEXT, market_key TEXT,
                    selection TEXT, match_label TEXT, feed_market_name TEXT, feed_selection_name TEXT,
                    decimal_odds REAL, edge REAL, ev REAL, model_prob_raw REAL, blended_prob REAL,
                    pricing_evidence_json TEXT, priced_at TEXT, recorded_at TEXT, is_value INT, result_status TEXT,
                    actual_value REAL)""")
    conn.execute("""CREATE TABLE match_results (id INTEGER PRIMARY KEY, match_id INT, winner_player_id INT,
                    source_provider TEXT, score_json TEXT, created_at TEXT)""")
    return conn


def _seed(conn, day, complete):
    conn.execute("INSERT INTO matches VALUES (1, ?, 'ACTIVE', 'composite', 11, 12, ?)", (f"{day}T10:00:00Z", day))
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


def _insert_live(conn, pid, day, featured_at="2026-12-01T00:00:00Z", label="21:00", run_id="r1"):
    conn.execute("""INSERT INTO featured_picks (prop_id, match_id, match_date, rank, run_label, market_key, selection,
                    match_label, start_time_utc, odds, edge, ev, model_prob, featured_at, feed_market_name,
                    feed_selection_name, run_id) VALUES (?,?,?,1,?,'k','s','l','t',2.0,0.1,0.1,0.5,?,'','',?)""",
                 (pid, pid, day, label, featured_at, run_id))


def _insert_shadow(conn, pid, day, featured_at="2026-12-01T00:00:00Z"):
    conn.execute("""INSERT INTO featured_shadow_picks (arm, prop_id, match_id, match_date, rank, run_label, market_key,
                    selection, start_time_utc, odds, featured_at, run_id) VALUES ('no_data_gate',?,?,?,1,'21:00','k','s','t',2.0,?,'r1')""",
                 (pid, pid, day, featured_at))


def _schemas(conn):
    featured.ensure_schema(conn)
    featured_shadow.ensure_schema(conn)


def _run(conn, day, label="21:00", live=True, shadow=True, run_id="r1"):
    if live:
        conn.execute("INSERT OR IGNORE INTO featured_run_log VALUES (?,?,?,?)", (day, label, run_id, f"{day}T00:00:00Z"))
    if shadow:
        conn.execute("INSERT OR IGNORE INTO featured_shadow_runs VALUES ('no_data_gate',?,?,?,?)",
                     (day, label, run_id, f"{day}T00:00:00Z"))


def test_old_rule_series_transition_day_only_original_21_00_pass():
    """過渡日只認原輪次（label 21:00、凍結 11-30 10:37:47Z，生產同款時間）；23:41 嗰注、同 label 之後重跑、晚咗 1 秒都唔入。"""
    conn = _db()
    _schemas(conn)
    conn.execute("INSERT INTO prop_tracker (id, result_status) VALUES (1,'WON'),(2,'LOST'),(3,'WON'),(4,'WON'),(5,'WON'),(6,'WON'),(7,'WON'),(8,'WON')")
    _insert_live(conn, 1, "2026-11-30", "2026-11-29T10:41:31Z")
    for pid in (2, 3):                                                 # 原輪次（生產嗰 5 注共用同一時刻）
        _insert_live(conn, pid, "2026-12-01", "2026-11-30T10:37:47Z", "21:00")
    _insert_live(conn, 4, "2026-12-01", "2026-11-30T12:41:09Z", "23:00")   # 23:41:09 悉尼，門檻後 live → 唔入
    _insert_live(conn, 5, "2026-12-01", "2026-11-30T12:41:10Z", "21:00")   # 同 label 重跑、凍結時刻唔同 → 唔入
    _insert_live(conn, 6, "2026-12-01", "2026-11-30T10:37:48Z", "21:00")   # 差 1 秒、唔係同一輪 → 唔入
    _insert_shadow(conn, 7, "2026-12-01", "2026-11-30T12:41:11Z")          # 過渡日 shadow → 唔入
    _insert_shadow(conn, 8, "2026-12-02", "2026-12-01T10:00:00Z")
    got = [r["prop_id"] for r in featured_shadow.old_rule_series(conn)]
    assert got == [1, 2, 3, 8]


def test_old_rule_series_ignores_gate_arm_timing_entirely():
    """過渡日純睇輪次身份：shadow 有冇出現、幾時出現都唔影響；gated live 即使早 shadow 1 秒都唔計。"""
    conn = _db()
    _schemas(conn)
    conn.execute("INSERT INTO prop_tracker (id, result_status) VALUES (1,'WON'),(2,'WON')")
    _insert_live(conn, 1, "2026-12-01", "2026-11-30T10:37:47Z", "21:00")
    _insert_live(conn, 2, "2026-12-01", "2026-11-30T12:41:10Z", "23:00")   # shadow 第一注 12:41:11 前 1 秒
    _insert_shadow(conn, 9, "2026-12-01", "2026-11-30T12:41:11Z")
    assert [r["prop_id"] for r in featured_shadow.old_rule_series(conn)] == [1]
    conn2 = _db()
    _schemas(conn2)
    conn2.execute("INSERT INTO prop_tracker (id, result_status) VALUES (1,'WON')")
    _insert_live(conn2, 1, "2026-12-01", "2026-11-30T10:37:47Z", "21:00")
    assert [r["prop_id"] for r in featured_shadow.old_rule_series(conn2)] == [1]       # 冇 shadow 都照入（唔再靠 gate arm 證據）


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


def test_600_live_with_shadow_run_markers_but_zero_picks_is_judged_as_zero_days(monkeypatch):
    """對照：shadow 有 run log、零注 = 真零注；同一批 live 600 注先可以判（GATE_HELPS）。"""
    monkeypatch.setattr(featured, "ODDS_CAP_SINCE", "2100-01-01")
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


def test_record_writes_run_markers_even_with_zero_picks(monkeypatch):
    monkeypatch.setattr(featured, "RULE", featured.PRE_MAX20_RULE)
    conn = _db()
    featured.record(conn, "2026-12-02", "21:00", now=_now("2026-12-02"), run_id="r")
    featured_shadow.record(conn, "2026-12-02", "21:00", now=_now("2026-12-02"), run_id="r")
    assert featured_shadow.paired_days(conn) == ["2026-12-02"]
    featured.record(conn, "2026-12-01", "21:00", now=_now("2026-12-01"))
    featured_shadow.record(conn, "2026-12-01", "21:00", now=_now("2026-12-01"))
    assert "2026-12-01" not in featured_shadow.paired_days(conn)                       # 過渡日剔走


def test_gate_inputs_is_read_only():
    conn = _db()
    conn.execute("PRAGMA query_only = ON")
    assert featured_shadow.gate_inputs(conn) == {"paired_days": [], "live": [], "shadow": [], "excluded_days": []}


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


# ---- round 3 per Sol：單一可用判準、逐輪配對、只計全結算配對日、已凍結 600 判決 ----

@pytest.mark.parametrize("profile", [
    ServeReturnProfile(1, "2026-12-01", MIN_SAMPLES, {"hold_rate": 0.7}, {}, None, None),
    ServeReturnProfile(1, "2026-12-01", MIN_SAMPLES - 1, {"hold_rate": 0.7}, {}, None, None),
    ServeReturnProfile(1, "2026-12-01", 20, {"hold_rate": None}, {}, None, None),
    ServeReturnProfile(1, "2026-12-01", 20, {"hold_rate": float("nan")}, {}, None, None),
    ServeReturnProfile(1, "2026-12-01", 20, {"hold_rate": 1.5}, {}, None, None),
    ServeReturnProfile(1, "2026-12-01", 20, {}, {}, None, None),
])
def test_in_memory_profile_and_asdict_agree_on_usability(profile):
    assert profile.is_usable == profile_dict_usable(asdict(profile))
    # 證據層（經 data_complete）同引擎判準一致
    other = {"matches": 20, "serve": {"hold_rate": 0.7}, "returning": {}}
    evidence = ev({"1": asdict(profile), "2": other})
    assert featured.data_complete(evidence, (1, 2)) == profile.is_usable


def test_featured_has_no_second_usability_definition():
    assert not hasattr(featured, "usable_profile")


def _pair_setup(conn, day="2026-12-02"):
    _schemas(conn)
    conn.execute("INSERT OR IGNORE INTO prop_tracker (id, result_status) VALUES (1,'WON'),(2,'WON'),(3,'WON')")
    return day


def test_unmatched_21_00_live_picks_make_day_unpaired_even_if_23_00_matched():
    """Sol 重現：只有 23:00 雙方有 log，21:00 live 注（冇 run log）照入分母 → 而家整日唔配對。"""
    conn = _db()
    day = _pair_setup(conn)
    _insert_live(conn, 1, day, label="21:00")
    _run(conn, day, label="23:00")
    assert featured_shadow.paired_days(conn) == []
    inp = featured_shadow.gate_inputs(conn)
    assert inp["live"] == []


def test_rerun_with_new_live_picks_but_no_shadow_rerun_is_unpaired():
    """同 label 重跑出新 live 注、shadow 冇跟跑：舊 log 唔准勾成配對。"""
    conn = _db()
    day = _pair_setup(conn)
    _insert_live(conn, 1, day, label="21:00", run_id="first")
    _run(conn, day, label="21:00", run_id="first")                      # 兩邊第一輪
    assert featured_shadow.paired_days(conn) == [day]
    conn.execute("INSERT OR IGNORE INTO featured_run_log VALUES (?,?,?,?)", (day, "21:00", "rerun", f"{day}T05:00:00Z"))
    _insert_live(conn, 2, day, label="21:00", run_id="rerun")           # 重跑多咗注，shadow 冇跟
    assert featured_shadow.paired_days(conn) == []
    _run(conn, day, label="21:00", run_id="rerun", live=False)           # shadow 補跑同一輪 → 再配對
    assert featured_shadow.paired_days(conn) == [day]


def test_pairing_matches_same_run_id_not_just_label():
    conn = _db()
    day = _pair_setup(conn)
    conn.execute("INSERT INTO featured_run_log VALUES (?,?,?,?)", (day, "21:00", "A", f"{day}T00:00:00Z"))
    conn.execute("INSERT INTO featured_shadow_runs VALUES ('no_data_gate',?,?,?,?)", (day, "21:00", "B", f"{day}T00:00:00Z"))
    assert featured_shadow.paired_days(conn) == []


def test_record_pair_uses_shared_run_id(monkeypatch):
    monkeypatch.setattr(featured, "RULE", featured.PRE_MAX20_RULE)
    conn = _db()
    day = "2026-12-02"
    featured.record(conn, day, "21:00", now=_now(day), run_id="X")
    featured_shadow.record(conn, day, "21:00", now=_now(day), run_id="X")
    assert featured_shadow.paired_days(conn) == [day]
    featured.record(conn, day, "21:00", now=_now("2026-12-03"), run_id="Y")      # live 重跑，shadow 冇
    assert featured_shadow.paired_days(conn) == []


def test_600_counts_only_fully_settled_paired_days():
    """Sol 重現：600 注達標但 CI 只用到 10 注／10 日。而家分母只計兩邊全結算嘅配對日。"""
    days = [f"2026-12-{d:02d}" for d in range(2, 32)]                    # 30 日
    live = []
    for i, d in enumerate(days):
        for _ in range(20):                                                # 每日 20 注 = 600 注
            live.append(_row(d, 1.0))
    # shadow 只有頭 10 日結算，其餘日子 shadow 仍有未結算注
    shadow = [_row(d, 1.0) for d in days[:10]] + [
        {"match_date": d, "unit_profit": None, "result_status": "PENDING"} for d in days[10:]]
    cmp = featured.gate_comparison(live, shadow, days)
    assert cmp["days"] == 10 and cmp["live_settled"] == 200               # 只計 10 個全結算日嘅 200 注
    assert cmp["verdict"] is None                                          # 未夠 600 → 唔判
    shadow_all = [_row(d, 1.0) for d in days]
    full = featured.gate_comparison(live, shadow_all, days)
    assert full["live_settled"] == 600 and full["verdict"] is not None


def test_gated_live_series_matches_progress_denominator():
    conn = _db()
    _schemas(conn)
    conn.execute("INSERT INTO prop_tracker (id, result_status) VALUES (1,'WON'),(2,'WON'),(3,'PENDING')")
    _insert_live(conn, 1, "2026-12-02")
    _insert_live(conn, 2, "2026-12-03")
    _run(conn, "2026-12-02")
    _run(conn, "2026-12-03")
    _insert_shadow(conn, 3, "2026-12-03")                                   # 12-03 shadow 未結算 → 12-03 唔計
    cmp = featured_shadow.gate_comparison(conn)
    series = featured_shadow.gated_live_series(conn)
    assert cmp["live_settled"] == 1 == featured.performance(series)["settled"]


def test_frozen_600_gate_verdict_wins_over_recompute():
    cmp = {"verdict": "GATE_HURTS", "live_settled": 700}
    state = {f"no_data_gate:{featured.GATE_FINAL_VERDICT}": {"verdict": "GATE_HELPS"}}
    assert featured.gate_display_verdict(cmp, state) == "GATE_HELPS"
    assert featured.gate_display_verdict(cmp, {}) == "GATE_HURTS"
    assert featured.gate_display_verdict({"verdict": None}, None) is None


def test_real_writes_unique_runs_and_unmatched_live_or_shadow(monkeypatch):
    monkeypatch.setattr(featured, "RULE", featured.PRE_MAX20_RULE)
    monkeypatch.setattr(featured, "meets_formal_profile", lambda *a, **k: True)
    monkeypatch.setattr("tennis_wc.pricing.families.family_for_market", lambda *a, **k: "first_set_winner")
    day, now = "2026-12-02", _now("2026-12-02")
    conn = _db()
    _seed(conn, day, True)
    first = featured.default_run_id("21:00", now)
    featured.record(conn, day, "21:00", now, run_id=first)
    featured_shadow.record(conn, day, "21:00", now, run_id=first)
    assert featured_shadow.paired_days(conn) == [day]
    assert conn.execute("SELECT run_id FROM featured_picks").fetchone()[0] == first
    assert conn.execute("SELECT run_id FROM featured_shadow_picks WHERE arm='no_data_gate'").fetchone()[0] == first
    conn.execute("UPDATE featured_picks SET run_id=NULL")
    assert featured_shadow.paired_days(conn) == []  # old frozen pick cannot borrow a later run
    conn.execute("UPDATE featured_picks SET run_id=?", (first,))
    candidate = featured.candidates(conn, day, now)[0]
    second = replace(candidate, prop_id=2, match_id=2)
    monkeypatch.setattr(featured, "candidates", lambda *a, **k: [second])
    assert len(featured.record(conn, day, "21:00", now)) == 1
    assert featured_shadow.paired_days(conn) == []
    ids = [r[0] for r in conn.execute("SELECT run_id FROM featured_run_log")]
    assert len(set(ids)) == 2
    conn.execute("DELETE FROM featured_picks WHERE prop_id=2")
    conn.execute("DELETE FROM featured_run_log WHERE run_id != ?", (first,))
    assert len(featured_shadow.record(conn, day, "21:00", now)["no_data_gate"]) == 1
    assert featured_shadow.paired_days(conn) == []


def test_gate_inputs_uses_single_read_snapshot(tmp_path, monkeypatch):
    path = tmp_path / "paired.sqlite"
    source = _db()
    _schemas(source)
    _run(source, "2026-12-02")
    source.commit()
    reader = sqlite3.connect(path)
    source.backup(reader)
    reader.execute("PRAGMA journal_mode=WAL")
    reader.row_factory = sqlite3.Row
    writer = sqlite3.connect(path)
    original = featured_shadow.paired_days

    written = []
    def concurrent_write(conn, *args):
        days = original(conn, *args)
        if not written:
            _insert_live(writer, 1, "2026-12-02", run_id="unmatched")
            writer.execute("INSERT INTO featured_run_log VALUES ('2026-12-02','21:00','unmatched','t')")
            writer.commit()
            written.append(True)
        return days

    monkeypatch.setattr(featured_shadow, "paired_days", concurrent_write)
    inp = featured_shadow.gate_inputs(reader)
    assert inp["paired_days"] == ["2026-12-02"] and inp["live"] == []
    monkeypatch.setattr(featured_shadow, "paired_days", original)
    assert featured_shadow.gate_inputs(reader)["paired_days"] == []
    reader.close()
    writer.close()


def test_forward_board_gate_uses_one_snapshot_with_concurrent_settlement(tmp_path, monkeypatch):
    from contextlib import contextmanager
    from tennis_wc.publish import telegram
    from tennis_wc.store import db

    monkeypatch.setattr(featured, "ODDS_CAP_SINCE", "2100-01-01")
    path = tmp_path / "board.sqlite"
    source = _db()
    _schemas(source)
    pid = 0
    for day_num in range(2, 32):
        day = f"2026-12-{day_num:02d}"
        _run(source, day)
        for _ in range(20 if day_num < 31 else 19):
            pid += 1
            source.execute("INSERT INTO prop_tracker (id, result_status) VALUES (?, 'WON')", (pid,))
            _insert_live(source, pid, day)
    assert pid == 599
    _run(source, "2027-01-01")
    source.execute("INSERT INTO prop_tracker (id, result_status) VALUES (600, 'PENDING')")
    _insert_live(source, 600, "2027-01-01")
    source.commit()
    reader = sqlite3.connect(path)
    source.backup(reader)
    reader.execute("PRAGMA journal_mode=WAL")
    reader.row_factory = sqlite3.Row
    writer = sqlite3.connect(path)

    @contextmanager
    def fake_connection():
        yield reader

    original = featured_shadow.gate_inputs
    calls = []

    def settle_after_snapshot(conn, *args):
        result = original(conn, *args)
        if args:
            return result
        calls.append(1)
        writer.execute("UPDATE prop_tracker SET result_status='WON' WHERE id=600")
        writer.commit()
        return result

    monkeypatch.setenv("WC_FORWARD_BOARD_ROOT", str(tmp_path / "board"))
    monkeypatch.setattr(db, "get_connection", fake_connection)
    monkeypatch.setattr(featured_shadow, "gate_inputs", settle_after_snapshot)
    import dataclasses   # 呢個測試量快照一致性；K253 已停 no_data_gate（總板會標已停），呢度用未停版本
    monkeypatch.setitem(featured_shadow.ARMS, "no_data_gate",
                        dataclasses.replace(featured_shadow.ARMS["no_data_gate"], stopped_since=None))

    def gate_row():
        telegram.publish_forward_board(tmp_path)
        rows = json.loads((tmp_path / "board" / "tennis.json").read_text())["tests"]
        return next(row for row in rows if row["key"] == "featured_gated")

    row = gate_row()
    assert len(calls) == 1
    assert (row["count"], row["status"], row.get("verdict")) == (599, "collecting", None)
    monkeypatch.setattr(featured_shadow, "gate_inputs", original)
    row = gate_row()
    assert (row["count"], row["status"], row["verdict"]) == (600, "ready", "GATE_HELPS")
    (tmp_path / telegram.FORWARD_STATE).write_text(json.dumps({"no_data_gate:600": {"verdict": "GATE_HURTS"}}))
    row = gate_row()
    assert (row["count"], row["status"], row["verdict"]) == (600, "decided", "GATE_HURTS")
    reader.close()
    writer.close()
    source.close()


def test_replay_rejects_seventeen_later_prices_instead_of_inventing_picks(monkeypatch):
    monkeypatch.setattr(featured, "meets_formal_profile", lambda *a, **k: True)
    monkeypatch.setattr("tennis_wc.pricing.families.family_for_market", lambda *a, **k: "first_set_winner")
    conn = _db()
    _seed(conn, "2026-12-02", complete=True)
    conn.execute("UPDATE prop_tracker SET priced_at='2026-12-02T03:00:00Z'")
    for i in range(2, 18):
        conn.execute("INSERT INTO prop_tracker SELECT ?, match_id, match_date, market_key, selection, match_label, feed_market_name, feed_selection_name, decimal_odds, edge, ev, model_prob_raw, blended_prob, pricing_evidence_json, priced_at, recorded_at, is_value, result_status, actual_value FROM prop_tracker WHERE id=1", (i,))
    assert len(featured.candidates(conn, "2026-12-02", _now("2026-12-02"), require_complete=False)) == 17
    with pytest.raises(featured.ReplayUnavailable, match="無法重播"):
        featured.candidates(conn, "2026-12-02", _now("2026-12-02"), pending_only=False)


def test_live_null_priced_at_matches_recorded_at_fallback(monkeypatch):
    monkeypatch.setattr(featured, "meets_formal_profile", lambda *a, **k: True)
    monkeypatch.setattr("tennis_wc.pricing.families.family_for_market", lambda *a, **k: "first_set_winner")
    conn = _db()
    _seed(conn, "2026-12-02", complete=True)
    expected = featured.candidates(conn, "2026-12-02", _now("2026-12-02"))
    conn.execute("UPDATE prop_tracker SET priced_at=NULL")
    assert [c.prop_id for c in featured.candidates(conn, "2026-12-02", _now("2026-12-02"))] == [c.prop_id for c in expected]


def test_replay_uses_observed_start_and_rejects_unknown(monkeypatch):
    monkeypatch.setattr(featured, "meets_formal_profile", lambda *a, **k: True)
    monkeypatch.setattr("tennis_wc.pricing.families.family_for_market", lambda *a, **k: "first_set_winner")
    conn = _db()
    _seed(conn, "2026-12-02", complete=True)
    with pytest.raises(featured.ReplayUnavailable, match="開賽時間"):
        featured.candidates(conn, "2026-12-02", _now("2026-12-02"), pending_only=False)
    conn.execute("CREATE TABLE fixture_observations (match_id INT, fixture_json TEXT, observed_at TEXT)")
    conn.execute("INSERT INTO fixture_observations VALUES (1, ?, ?)",
                 (json.dumps({"start_time_utc": "2026-12-02T01:30:00Z", "fixture_status": "ACTIVE"}), "2026-12-02T01:00:00Z"))
    assert featured.candidates(conn, "2026-12-02", _now("2026-12-02"), pending_only=False) == []
    conn.execute("UPDATE fixture_observations SET fixture_json=?", (json.dumps({"start_time_utc": "2026-12-02T03:00:00Z", "fixture_status": "ACTIVE"}),))
    picks = featured.candidates(conn, "2026-12-02", _now("2026-12-02"), pending_only=False)
    assert len(picks) == 1 and featured._utc(picks[0].start_time_utc).hour == 3


def test_record_freezes_pricing_evidence_before_reprice(monkeypatch):
    monkeypatch.setattr(featured, 'meets_formal_profile', lambda *a, **k: True)
    monkeypatch.setattr('tennis_wc.pricing.families.family_for_market', lambda *a, **k: 'first_set_winner')
    conn = _db()
    _seed(conn, '2026-12-02', complete=True)
    pricing = json.loads(conn.execute('SELECT pricing_evidence_json FROM prop_tracker').fetchone()[0])
    pricing['fixture'] = {'round': 'Q1'}
    conn.execute('UPDATE prop_tracker SET pricing_evidence_json=?', (json.dumps(pricing),))
    featured.record(conn, '2026-12-02', '21:00', _now('2026-12-02'))
    conn.execute('UPDATE prop_tracker SET model_prob_raw=0.7541, pricing_evidence_json=NULL')
    frozen = json.loads(conn.execute('SELECT frozen_evidence_json FROM featured_picks').fetchone()[0])
    assert frozen['prop']['model_prob_raw'] == 0.6
    assert json.loads(frozen['prop']['pricing_evidence_json'])['fixture']['round'] == 'Q1'
    assert featured.record(conn, '2026-12-02', '23:00', _now('2026-12-02')) == []
    assert json.loads(conn.execute('SELECT frozen_evidence_json FROM featured_picks').fetchone()[0]) == frozen


def test_replay_status_is_pre_change_state_of_first_later_transition(monkeypatch):
    """轉換行封存「改之前」狀態：輪次之後先改 DISPUTED 照揀，無法斷定就報無法重播。"""
    monkeypatch.setattr(featured, "meets_formal_profile", lambda *a, **k: True)
    monkeypatch.setattr("tennis_wc.pricing.families.family_for_market", lambda *a, **k: "first_set_winner")
    conn = _db()
    _seed(conn, "2026-12-02", complete=True)
    conn.execute("CREATE TABLE fixture_observations (match_id INT, fixture_json TEXT, observed_at TEXT)")
    start = json.dumps({"start_time_utc": "2026-12-02T03:00:00Z"})
    conn.execute("INSERT INTO fixture_observations VALUES (1, ?, ?)", (start, "2026-12-02T01:00:00Z"))
    conn.execute("UPDATE matches SET fixture_status='DISPUTED'")
    now = _now("2026-12-02")
    # 輪次後（03:00）先 DISPUTED，封存舊 ACTIVE -> 輪次時係 ACTIVE
    pre = json.dumps({"start_time_utc": "2026-12-02T03:00:00Z", "fixture_status": "ACTIVE"})
    conn.execute("INSERT INTO fixture_observations VALUES (1, ?, ?)", (pre, "2026-12-02T03:30:00Z"))
    assert len(featured.candidates(conn, "2026-12-02", now, pending_only=False)) == 1
    assert featured.candidates(conn, "2026-12-02", now) == []          # live 用現狀，唔變
    # 轉換行冇封存狀態 -> 無法斷定
    conn.execute("UPDATE fixture_observations SET fixture_json=? WHERE observed_at LIKE '%03:30%'", (start,))
    conn.execute("DELETE FROM fixture_observations WHERE observed_at LIKE '%03:30%'")
    # 無轉換行 + 現狀 DISPUTED = 輪次時已 DISPUTED
    assert featured.candidates(conn, "2026-12-02", now, pending_only=False) == []
    conn.execute("UPDATE matches SET fixture_status=NULL")
    with pytest.raises(featured.ReplayUnavailable, match="賽事狀態"):
        featured.candidates(conn, "2026-12-02", now, pending_only=False)


def test_gate_switches_to_uncapped_gated_arm_and_its_run_log():
    conn = _db()
    _schemas(conn)
    for day, base in [('2026-12-13', 10), ('2026-12-14', 20), ('2026-12-15', 30), ('2026-12-16', 40)]:
        conn.execute("INSERT INTO prop_tracker (id, result_status) VALUES (?,'WON'),(?,'LOST'),(?,'WON')", (base, base+1, base+2))
        _insert_live(conn, base, day)
        _insert_shadow(conn, base+1, day)
        _insert_shadow(conn, base+2, day)
        conn.execute("UPDATE featured_shadow_picks SET arm='no_odds_cap' WHERE prop_id=?", (base+2,))
        _run(conn, day)
        if day != '2026-12-15':
            conn.execute("INSERT INTO featured_shadow_runs VALUES ('no_odds_cap',?,?,?,?)", (day, '21:00', 'r1', day))
        if day == '2026-12-16':
            conn.execute("DELETE FROM featured_shadow_runs WHERE arm='no_data_gate' AND match_date=?", (day,))
    inp = featured_shadow.gate_inputs(conn)
    assert inp['paired_days'] == ['2026-12-13', '2026-12-14']
    assert [r['prop_id'] for r in inp['live']] == [10, 22]
    assert [r['prop_id'] for r in inp['shadow']] == [11, 21]


def test_gate_notification_failure_freezes_and_retries(tmp_path, monkeypatch):
    from contextlib import contextmanager
    import tennis_wc.publish.telegram as telegram
    import tennis_wc.store.db as db
    import tennis_wc.select.featured_shadow as shadow

    @contextmanager
    def connection():
        yield None

    monkeypatch.setattr(db, 'get_connection', connection)
    result = {'verdict': 'GATE_HURTS', 'live_settled': 600, 'ci_low': -2., 'ci_high': -1.,
              'paired_days': 60, 'days': 60, 'total_diff': -3., 'mean_daily_diff': -.05}
    monkeypatch.setattr(shadow, 'gate_comparison', lambda _: result)
    sent = []
    monkeypatch.setattr(telegram, 'notify', lambda msg, audience: sent.append(msg) or len(sent) > 1)
    assert telegram.gate_forward_milestone(tmp_path) == 'GATE_HURTS'
    result['verdict'] = 'GATE_HELPS'
    assert telegram.gate_forward_milestone(tmp_path) == 'GATE_HURTS'
    assert sent[0] == sent[1]


def test_inactive_or_delisted_fixture_cannot_create_new_pick(monkeypatch):
    from tennis_wc.store.markets import record_market_capture
    monkeypatch.setattr(featured, 'meets_formal_profile', lambda *a, **k: True)
    monkeypatch.setattr('tennis_wc.pricing.families.family_for_market', lambda *a, **k: 'first_set_winner')
    c = _db()
    day = '2026-12-02'
    _seed(c, day, True)
    c.execute("UPDATE matches SET fixture_status='ACTIVE'")
    assert len(featured.candidates(c, day, _now(day))) == 1
    record_market_capture(c, 1, {'event_id': '1', 'listed': False}, 'sportsbet', 1, day+'T01:30:00Z', 'market_odds_snapshots')
    assert featured.candidates(c, day, _now(day)) == []
    c.execute("DELETE FROM market_captures")
    c.execute("UPDATE matches SET fixture_status='NOT_LISTED'")
    assert featured.candidates(c, day, _now(day)) == []


def test_replay_uses_active_and_capture_at_decision_time(monkeypatch):
    from tennis_wc.store.markets import record_market_capture
    monkeypatch.setattr(featured, 'meets_formal_profile', lambda *a, **k: True)
    monkeypatch.setattr('tennis_wc.pricing.families.family_for_market', lambda *a, **k: 'first_set_winner')
    c = _db(); day = '2026-12-02'; _seed(c, day, True)
    c.execute('CREATE TABLE fixture_observations (match_id INT, fixture_json TEXT, observed_at TEXT)')
    c.execute('INSERT INTO fixture_observations VALUES (1, ?, ?)',
              (json.dumps({'start_time_utc': day+'T10:00:00Z', 'fixture_status': 'ACTIVE'}), day+'T01:00:00Z'))
    record_market_capture(c, 1, {'event_id':'1', 'listed':False}, 'sportsbet', 1, day+'T01:30:00Z', 'market_odds_snapshots')
    assert featured.candidates(c, day, _now(day), pending_only=False) == []
    c.execute("UPDATE market_captures SET captured_at=?", (day+'T02:00:01Z',))
    assert len(featured.candidates(c, day, _now(day), pending_only=False)) == 1
    c.execute("UPDATE market_captures SET captured_at=?", (day+'T02:00:00Z',))
    assert featured.candidates(c, day, _now(day), pending_only=False) == []
    c.execute('DELETE FROM market_captures')
    for status in ('NOT_LISTED', 'SUPERSEDED'):
        c.execute('UPDATE matches SET fixture_status=?', (status,))
        assert featured.candidates(c, day, _now(day), pending_only=False) == []


def test_withdrawn_individual_market_excluded_from_live_and_shadow(monkeypatch):
    from tennis_wc.store.markets import record_market_capture
    monkeypatch.setattr(featured, 'meets_formal_profile', lambda *a, **k: True)
    monkeypatch.setattr('tennis_wc.pricing.families.family_for_market', lambda *a, **k: 'first_set_winner')
    c = _db(); day = '2026-12-02'; _seed(c, day, True)
    c.execute("UPDATE prop_tracker SET feed_market_name='First Set Winner', feed_selection_name='A'")
    c.executescript('''CREATE TABLE market_odds_snapshots (match_id INT, raw_response_id INT, source_provider TEXT, bookmaker TEXT, market_name TEXT, selection_name TEXT, odds REAL);
      CREATE TABLE raw_api_responses (id INT, endpoint TEXT, response_json TEXT);''')
    record_market_capture(c, 1, {'event_id':'1'}, 'sportsbet', 1, day+'T01:10:00Z', 'market_odds_snapshots')
    c.execute("INSERT INTO market_odds_snapshots VALUES (1,1,'sportsbet','sportsbet','First Set Winner','A',1.9)")
    assert len(featured.candidates(c, day, _now(day), require_complete=False)) == 1
    record_market_capture(c, 1, {'event_id':'1'}, 'sportsbet', 2, day+'T01:30:00Z', 'market_odds_snapshots')
    c.execute('INSERT INTO raw_api_responses VALUES (2,?,?)', ('/event-odds', json.dumps({'market_coverage': {'groups_failed': []}})))
    assert featured.candidates(c, day, _now(day), require_complete=False) == []
    c.execute('UPDATE raw_api_responses SET response_json=?', (json.dumps({'market_coverage': {'groups_failed': ['timeout']}}),))
    assert len(featured.candidates(c, day, _now(day), require_complete=False)) == 1
    c.execute('UPDATE raw_api_responses SET response_json=?', (json.dumps({'market_coverage': {'groups_failed': []}}),))
    assert not featured.record(c, day, '21:00', _now(day))
    assert all(not rows for rows in featured_shadow.record(c, day, '21:00', _now(day)).values())


def test_rollback_rejects_stale_ml_prediction_under_both_elo_rules(monkeypatch):
    from tennis_wc.model import ml_alone
    monkeypatch.setattr(featured, 'meets_formal_profile', lambda *a, **k: True)
    monkeypatch.setattr('tennis_wc.pricing.families.family_for_market', lambda *a, **k: 'first_set_winner')
    monkeypatch.setattr(ml_alone, 'active', lambda: False)
    conn = _db()
    _seed(conn, '2026-12-02', complete=True)
    conn.execute('CREATE TABLE predictions (id INTEGER, match_id INTEGER, pricing_json TEXT)')
    pricing = json.dumps({'pricing': {'model': {'elo_code': 'v2', 'ml_alone': {'used': True}}}})
    conn.execute('INSERT INTO predictions VALUES (1, 1, ?)', (pricing,))
    evidence = json.loads(conn.execute('SELECT pricing_evidence_json FROM prop_tracker').fetchone()[0])
    evidence.update(elo_code='v2', match_prediction_id=1)
    conn.execute('UPDATE prop_tracker SET pricing_evidence_json=?', (json.dumps(evidence),))
    for rule in (featured.ELO2_RULE, featured.MAX20_RULE):
        monkeypatch.setattr(featured, 'RULE', rule)
        assert featured.live_candidates(conn, '2026-12-02', _now('2026-12-02')) == []
    conn.execute('UPDATE predictions SET pricing_json=?', (json.dumps({'pricing': {'model': {'elo_code': 'v2'}}}),))
    assert len(featured.live_candidates(conn, '2026-12-02', _now('2026-12-02'))) == 1


def test_live_old_rule_rejects_withdrawn_ml_prediction(monkeypatch):
    from tennis_wc.model import ml_alone
    day = '2026-12-02'
    conn = _db()
    _seed(conn, day, complete=True)
    conn.execute('CREATE TABLE predictions (id INTEGER, match_id INTEGER, pricing_json TEXT)')
    evidence = json.loads(ev({'11': prof(20), '12': prof(20)}))
    evidence.update(elo_code='v2', match_prediction_id=1)
    conn.execute('UPDATE prop_tracker SET pricing_evidence_json=?', (json.dumps(evidence),))
    conn.execute('INSERT INTO predictions VALUES (1, 1, ?)', (json.dumps({'pricing': {'model': {'elo_code': 'v2', 'ml_alone': {'used': True}}}}),))
    monkeypatch.setattr(featured, 'RULE', featured.MAX20_RULE)
    monkeypatch.setattr(featured, 'meets_formal_profile', lambda *a, **k: True)
    monkeypatch.setattr('tennis_wc.pricing.families.family_for_market', lambda *a, **k: 'first_set_winner')
    monkeypatch.setenv(ml_alone.SWITCH, '0')
    assert featured.live_candidates(conn, day, _now(day)) == []
    conn.execute('UPDATE predictions SET match_id=2')
    assert featured.live_candidates(conn, day, _now(day)) == []
    conn.execute('UPDATE predictions SET match_id=1, pricing_json=?', ('{}',))
    assert featured.live_candidates(conn, day, _now(day)) == []
    conn.execute('UPDATE predictions SET pricing_json=?', (json.dumps({'pricing': {'model': {'elo_code': 'v1'}}}),))
    assert len(featured.live_candidates(conn, day, _now(day))) == 1
    assert len(featured.live_candidates(conn, day, _now(day))) == 1
    assert featured.live_candidates(conn, day, datetime.fromisoformat(f'{day}T10:00:00+00:00')) == []


@pytest.mark.parametrize("rule,day", [
    (featured.MAX20_RULE, "2026-12-02"),
    (featured.ELO2_RULE, "2026-12-28"),
    (featured.K253_RULE, featured.K253_SINCE),
    (featured.K253_ELO1_RULE, featured.K253_SINCE),
])
def test_rollback_rechecks_supplied_candidate_pools_at_recording(monkeypatch, rule, day):
    from tennis_wc.model import ml_alone
    from tennis_wc.select import featured_shadow

    monkeypatch.setattr(featured, "RULE", rule)
    monkeypatch.setattr(featured, "main_tier", lambda *a: True)
    now = _now(day)
    conn = _db()
    _seed(conn, day, complete=True)
    conn.execute('CREATE TABLE predictions (id INTEGER, match_id INTEGER, pricing_json TEXT)')
    payload = {'pricing': {'model': {'elo_code': 'v2', 'ml_alone': {'used': True}}}}
    conn.execute('INSERT INTO predictions VALUES (1, 1, ?)', (json.dumps(payload),))
    evidence = json.loads(conn.execute('SELECT pricing_evidence_json FROM prop_tracker').fetchone()[0])
    evidence.update(elo_code='v2', match_prediction_id=1)
    conn.execute('UPDATE prop_tracker SET pricing_evidence_json=?', (json.dumps(evidence),))
    monkeypatch.setattr(featured, 'meets_formal_profile', lambda *a, **k: True)
    monkeypatch.setattr('tennis_wc.pricing.families.family_for_market', lambda *a, **k: 'first_set_winner')
    monkeypatch.setattr(ml_alone, 'active', ml_alone.enabled)

    monkeypatch.setenv(ml_alone.SWITCH, '1')
    pool = featured.live_candidates(conn, day, now)
    assert len(pool) == 1
    monkeypatch.setenv(ml_alone.SWITCH, '0')
    assert featured.candidates(conn, day, now) == []
    assert featured.record(conn, day, 'retry', now, pool=pool) == []
    assert all(not rows for rows in featured_shadow.record(conn, day, 'retry', now, candidates=pool, complete_pool=pool).values())
    assert featured.picks_with_results(conn) == []

    payload['pricing']['model']['ml_alone']['used'] = False
    conn.execute('INSERT INTO predictions VALUES (2, 1, ?)', (json.dumps(payload),))
    evidence['match_prediction_id'] = 2
    conn.execute('UPDATE prop_tracker SET pricing_evidence_json=?', (json.dumps(evidence),))
    new_pool = featured.live_candidates(conn, day, now)
    assert len(new_pool) == 1
    assert len(featured.record(conn, day, 'new price', now, pool=new_pool)) == 1
    assert featured.record(conn, day, 'retry', now, pool=new_pool) == []


@pytest.mark.parametrize("rule", [featured.ELO2_RULE, featured.K253_RULE])
def test_supplied_pool_rechecks_v2_pricing_witness(monkeypatch, rule):
    day = featured.K253_SINCE
    now = _now(day)
    conn = _db()
    _seed(conn, day, complete=True)
    conn.execute('CREATE TABLE predictions (id INTEGER, match_id INTEGER, pricing_json TEXT)')
    monkeypatch.setattr(featured, "RULE", featured.K253_ELO1_RULE)
    monkeypatch.setattr(featured, "main_tier", lambda *a: True)
    monkeypatch.setattr(featured, "meets_formal_profile", lambda *a: True)
    monkeypatch.setattr('tennis_wc.pricing.families.family_for_market', lambda *a: 'first_set_winner')
    evidence = json.loads(conn.execute("SELECT pricing_evidence_json FROM prop_tracker").fetchone()[0])
    evidence.update(elo_code="v2", match_prediction_id=1)
    conn.execute("UPDATE prop_tracker SET pricing_evidence_json=?", (json.dumps(evidence),))
    conn.execute("INSERT INTO predictions VALUES (1,1,?)", (json.dumps({"pricing": {"model": {"elo_code": "v1"}}}),))
    pool = featured.candidates(conn, day, now)
    assert len(pool) == 1
    monkeypatch.setattr(featured, "RULE", rule)
    assert featured.candidates(conn, day, now) == []
    assert featured.record(conn, day, "retry", now, pool=pool) == []
    assert all(not rows for rows in featured_shadow.record(conn, day, "retry", now, candidates=pool,
                                                           complete_pool=pool, state={}).values())


@pytest.mark.parametrize("supply_pool", [True, False])
def test_shadow_builds_complete_subset_from_one_snapshot(monkeypatch, supply_pool):
    day = featured.K253_SINCE
    conn = _db()
    _seed(conn, day, complete=False)
    monkeypatch.setattr(featured, "meets_formal_profile", lambda *a: True)
    monkeypatch.setattr('tennis_wc.pricing.families.family_for_market', lambda *a: 'first_set_winner')
    original = featured.candidates
    queries = []
    def candidates(*args, **kwargs):
        queries.append(kwargs)
        return original(*args, **kwargs)
    monkeypatch.setattr(featured, "candidates", candidates)
    now = _now(day)
    pool = featured.candidates(conn, day, now, require_complete=False) if supply_pool else None
    rows = featured_shadow.record(conn, day, 'retry', now, candidates=pool, state={})
    assert [r["prop_id"] for r in rows["cap3"]] == [1]
    assert rows["pre_max20"] == []
    assert len(queries) == 1


def test_raw_pool_cannot_bypass_complete_profiles_on_main_or_shadow(monkeypatch):
    day = featured.K253_SINCE
    conn = _db()
    _seed(conn, day, complete=False)
    monkeypatch.setattr(featured, "RULE", featured.K253_ELO1_RULE)
    monkeypatch.setattr(featured, "main_tier", lambda *a: True)
    monkeypatch.setattr(featured, "meets_formal_profile", lambda *a: True)
    monkeypatch.setattr('tennis_wc.pricing.families.family_for_market', lambda *a: 'first_set_winner')
    now = _now(day)
    evidence = json.loads(conn.execute("SELECT pricing_evidence_json FROM prop_tracker").fetchone()[0])
    evidence.update(elo_code="v1", match_prediction_id=None)
    conn.execute("UPDATE prop_tracker SET pricing_evidence_json=?", (json.dumps(evidence),))
    raw = featured.candidates(conn, day, now, require_complete=False)
    assert len(raw) == 1 and not featured.candidates(conn, day, now)
    assert not featured.record(conn, day, "retry", now, pool=raw)
    rows = featured_shadow.record(conn, day, "retry", now, candidates=raw, complete_pool=raw, state={})
    assert rows["pre_max20"] == [] and len(rows["cap3"]) == 1


def test_k253_elo1_distinguishes_no_prediction_from_missing_witness(monkeypatch):
    day = featured.K253_SINCE
    conn = _db()
    _seed(conn, day, complete=True)
    monkeypatch.setattr(featured, 'RULE', featured.K253_ELO1_RULE)
    monkeypatch.setenv('TENNIS_ML_ALONE', '0')
    monkeypatch.setattr(featured, 'meets_formal_profile', lambda *a: True)
    monkeypatch.setattr('tennis_wc.pricing.families.family_for_market', lambda *a: 'first_set_winner')
    evidence = json.loads(conn.execute("SELECT pricing_evidence_json FROM prop_tracker").fetchone()[0])
    evidence.update(elo_code="v1")
    conn.execute("UPDATE prop_tracker SET pricing_evidence_json=?", (json.dumps(evidence),))
    assert not featured.candidates(conn, day, _now(day))
    evidence["match_prediction_id"] = None  # 封存嗰刻明確冇用勝率預測
    conn.execute("UPDATE prop_tracker SET pricing_evidence_json=?", (json.dumps(evidence),))
    assert len(featured.candidates(conn, day, _now(day))) == 1
