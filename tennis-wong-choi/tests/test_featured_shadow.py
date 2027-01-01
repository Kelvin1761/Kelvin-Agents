import json
import sqlite3
from datetime import datetime, timezone

import pytest

from conftest import complete_pick_evidence

import tennis_wc.select.featured as F
import tennis_wc.select.featured_shadow as S


def cand(prop_id, match_id, edge, odds=2.0, market_key="first_set_winner_1"):
    return F.Candidate(prop_id=prop_id, match_id=match_id, market_key=market_key,
                       selection="A", match_label=f"M{match_id}", start_time_utc="2026-11-07T01:00:00Z",
                       odds=odds, edge=edge, ev=0.05, model_prob=0.5, frozen_evidence_json=complete_pick_evidence())


@pytest.fixture
def conn():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.execute("CREATE TABLE prop_tracker (id INTEGER PRIMARY KEY, result_status TEXT, actual_value REAL)")
    c.execute("CREATE TABLE matches (id INTEGER PRIMARY KEY, player_a_id INTEGER, player_b_id INTEGER, match_date TEXT)")
    c.execute("CREATE TABLE match_results (id INTEGER PRIMARY KEY, match_id INTEGER, winner_player_id INTEGER, "
              "source_provider TEXT, score_json TEXT, created_at TEXT)")
    return c


NOW = datetime(2026, 11, 6, 10, 0, tzinfo=timezone.utc)


def test_cap3_drops_long_prices_and_takes_next_best_in_match(conn):
    pool = [cand(1, 1, 0.40, odds=3.0), cand(2, 1, 0.10, odds=1.8), cand(3, 2, 0.30, odds=4.5)]
    added = S.record(conn, "2026-11-07", "21:00", NOW, candidates=pool)["cap3"]
    assert [r["prop_id"] for r in added] == [2]  # 3.0 itself is excluded; match 2 has nothing under 3


def test_relisted_fixture_is_deduplicated_after_arm_filter(conn):
    """I589：同一場兩個編號只計一注；新編號賠率過唔到 cap3 時，舊編號仍然可以入選。"""
    conn.executemany("INSERT INTO matches VALUES (?, 1, 2, '2026-11-07')", [(11,), (22,)])
    added = S.record(conn, "2026-11-07", "21:00", NOW, candidates=[cand(1, 11, 0.2, odds=2.9), cand(2, 22, 0.2, odds=3.1)])
    assert [r["match_id"] for r in added["cap3"]] == [11]
    again = S.record(conn, "2026-11-07", "23:00", NOW, candidates=[cand(3, 22, 0.2, odds=2.5)])
    assert again["cap3"] == []


def test_shadow_is_independent_of_real_featured_and_frozen(conn):
    F.ensure_schema(conn)
    pool = [cand(1, 1, 0.40, odds=3.5), cand(2, 1, 0.10, odds=1.8)]
    S.record(conn, "2026-11-07", "21:00", NOW, candidates=pool)
    # Later pass: better price on the same match must not replace the frozen shadow pick.
    again = S.record(conn, "2026-11-07", "23:00", NOW, candidates=[cand(9, 1, 0.9, odds=2.0)])
    assert again["cap3"] == []
    assert conn.execute("SELECT count(*) FROM featured_picks").fetchone()[0] == 0
    assert conn.execute("SELECT prop_id FROM featured_shadow_picks").fetchone()[0] == 2


def test_daily_cap_applies_per_arm(conn):
    pool = [cand(i, i, i / 100) for i in range(1, 15)]
    assert len(S.record(conn, "2026-11-07", "21:00", NOW, candidates=pool)["cap3"]) == F.MAX_PER_DAY


def test_results_and_performance(conn):
    S.record(conn, "2026-11-07", "21:00", NOW, candidates=[cand(1, 1, 0.2, odds=2.5), cand(2, 2, 0.1)])
    conn.executemany("INSERT INTO prop_tracker VALUES (?,?,NULL)", [(1, "WON"), (2, "LOST")])
    perf = F.performance(S.picks_with_results(conn, "cap3"))
    assert perf["settled"] == 2 and perf["pnl"] == pytest.approx(0.5)


def test_milestone_sends_once_per_arm(tmp_path, monkeypatch, conn):
    import tennis_wc.publish.telegram as T
    import tennis_wc.store.db as db
    from contextlib import contextmanager

    S.record(conn, "2026-11-07", "21:00", NOW, candidates=[cand(1, 1, 0.2)])
    rows = [{"prop_id": i, "match_date": "2026-11-07", "result_status": "WON", "unit_profit": 1.0} for i in range(250)]

    @contextmanager
    def fake_conn():
        yield conn

    monkeypatch.setattr(db, "get_connection", fake_conn)
    monkeypatch.setattr(S, "picks_with_results", lambda c, arm, **kw: rows)
    sent = []
    monkeypatch.setattr(T, "notify", lambda msg, audience: sent.append((msg, audience)) or True)
    assert T.shadow_forward_milestones(tmp_path)["cap3"] == "ELIGIBLE_FOR_RELEASE_REVIEW"
    assert T.shadow_forward_milestones(tmp_path)["cap3"] is None
    assert len(sent) == len(S.ARMS) - 3 and all(audience == "primary" for _, audience in sent)
    assert any("cap3" in msg for msg, _ in sent)
    assert "cap3:250" in json.loads((tmp_path / T.FORWARD_STATE).read_text())


def test_no_game_hcp_skips_full_match_game_handicap_only(conn):
    pool = [cand(1, 1, 0.40, market_key="player_game_handicap_2.5"),
            cand(2, 1, 0.10),                                                  # same match, next best
            cand(3, 2, 0.30, market_key="player_first_set_game_handicap_1.5"),  # first-set handicap stays
            cand(4, 3, 0.35, market_key="player_game_handicap_1.5")]           # nothing else in match 3
    added = S.record(conn, "2026-11-07", "21:00", NOW, candidates=pool)
    assert sorted(r["prop_id"] for r in added["no_game_hcp"]) == [2, 3]
    # The other arm is unaffected: cap3 still takes the game handicap.
    assert sorted(r["prop_id"] for r in added["cap3"]) == [1, 3, 4]


def test_every_arm_names_its_experiment():
    assert all(arm.experiment.startswith("EXP-") for arm in S.ARMS.values())


def test_max_disagree20_boundary_keeps_020_drops_02001(conn):
    pool = [cand(1, 1, 0.2001), cand(2, 1, 0.05),   # match 1: top edge too far from market -> next best
            cand(3, 2, 0.20),                       # exactly 20pp stays
            cand(4, 3, 0.35)]                       # nothing else in match 3
    added = S.record(conn, "2026-11-07", "21:00", NOW, candidates=pool)
    assert sorted(r["prop_id"] for r in added["max_disagree20"]) == [2, 3]
    # Existing arms see the same pool unchanged.
    assert sorted(r["prop_id"] for r in added["cap3"]) == [1, 3, 4]
    assert sorted(r["prop_id"] for r in added["no_game_hcp"]) == [1, 3, 4]


def test_existing_arms_have_no_disagreement_limit():
    assert S.ARMS["cap3"].max_disagreement is None
    assert S.ARMS["no_game_hcp"].max_disagreement is None
    arm = S.ARMS["max_disagree20"]
    assert (arm.experiment, arm.max_disagreement, arm.max_odds_exclusive, arm.excluded_families) == (
        "EXP-20261125-10", 0.20, float("inf"), frozenset())
    assert arm.label == S.ARM_LABELS["max_disagree20"] == "唔揀模型同市場差距 >20pp"


def test_max_disagree20_reaches_milestone(tmp_path, monkeypatch, conn):
    import tennis_wc.publish.telegram as T
    import tennis_wc.store.db as db
    from contextlib import contextmanager

    rows = [{"prop_id": i, "match_date": "2026-11-07", "result_status": "WON", "unit_profit": 1.0} for i in range(250)]

    @contextmanager
    def fake_conn():
        yield conn

    monkeypatch.setattr(db, "get_connection", fake_conn)
    monkeypatch.setattr(S, "picks_with_results", lambda c, arm, **kw: rows)
    sent = []
    monkeypatch.setattr(T, "notify", lambda msg, audience: sent.append((msg, audience)) or True)
    out = T.shadow_forward_milestones(tmp_path)
    assert out["max_disagree20"] == "ELIGIBLE_FOR_RELEASE_REVIEW"
    assert any("max_disagree20" in msg and "EXP-20261125-10" in msg and a == "primary" for msg, a in sent)


def test_forward_board_lists_max_disagree20(tmp_path, monkeypatch, conn):
    import tennis_wc.publish.telegram as T
    import tennis_wc.select.sharp_forward as SF
    import tennis_wc.store.db as db
    from contextlib import contextmanager

    @contextmanager
    def fake_conn():
        yield conn

    monkeypatch.setenv("WC_FORWARD_BOARD_ROOT", str(tmp_path / "board"))
    monkeypatch.setattr(db, "get_connection", fake_conn)
    monkeypatch.setattr(F, "picks_with_results", lambda c, **kw: [])
    monkeypatch.setattr(S, "picks_with_results", lambda c, arm, **kw: [])
    monkeypatch.setattr(SF, "picks_with_results", lambda c: [])
    T.publish_forward_board(tmp_path)
    tests = json.loads((tmp_path / "board" / "tennis.json").read_text())["tests"]
    row = next(t for t in tests if t["key"] == "shadow_max_disagree20")
    assert row["experiment"] == "EXP-20261125-10" and "20pp" in row["label"]


def test_forward_board_shows_stopped_frozen_result(tmp_path, monkeypatch, conn):
    import tennis_wc.publish.telegram as T
    import tennis_wc.select.sharp_forward as SF
    import tennis_wc.store.db as db
    from contextlib import contextmanager

    @contextmanager
    def fake_conn():
        yield conn

    rows = [{"match_date": "2026-11-07", "result_status": "WON", "unit_profit": 1.0}] * 260   # 即時重算 = ELIGIBLE
    monkeypatch.setenv("WC_FORWARD_BOARD_ROOT", str(tmp_path / "board"))
    monkeypatch.setattr(db, "get_connection", fake_conn)
    monkeypatch.setattr(S, "old_rule_series", lambda c: rows)
    monkeypatch.setattr(F, "picks_with_results", lambda c, **kw: [])
    monkeypatch.setattr(S, "picks_with_results", lambda c, arm, **kw: [])
    monkeypatch.setattr(SF, "picks_with_results", lambda c: [])
    (tmp_path / T.FORWARD_STATE).write_text(json.dumps({"250": {"verdict": "CONTINUE_TO_600", "settled": 250}}))
    T.publish_forward_board(tmp_path)
    tests = json.loads((tmp_path / "board" / "tennis.json").read_text())["tests"]
    row = next(t for t in tests if t["key"] == "featured")
    assert row["status"] == "stop" and row["count"] == 267
    assert row["note"] == "REJECT，Kelvin 2026-12-08"
    assert row["roi"] == -0.20912734082397014


def test_live_odds_cap_date_switch(conn, monkeypatch):
    monkeypatch.setattr(F, "RULE", F.PRE_MAX20_RULE)
    monkeypatch.setattr(F, "candidates", lambda *a, **kw: [cand(1, 1, 0.4, 3.0), cand(2, 2, 0.3, 2.99)])
    assert len(F.record(conn, "2026-12-13", "21:00", NOW)) == 2
    conn.execute("DELETE FROM featured_picks")  # isolate the date-switch rule from global uniqueness
    assert [r["prop_id"] for r in F.record(conn, "2026-12-14", "21:00", NOW)] == [2]
    assert S.ARMS["no_odds_cap"].since == F.ODDS_CAP_SINCE
    assert S.ARMS["no_odds_cap"].experiment == "EXP-20261212-03"


@pytest.mark.parametrize("upper, expected", [(-1, "建議撤回 cap3（等 Kelvin）"), (0, "保留")])
def test_cap_milestone_verdict_and_freeze(conn, tmp_path, monkeypatch, upper, expected):
    monkeypatch.delenv("WC_TELEGRAM_DISABLE", raising=False)
    from contextlib import contextmanager
    import tennis_wc.publish.telegram as T
    import tennis_wc.store.db as db

    @contextmanager
    def fake_conn():
        yield conn
    monkeypatch.setattr(db, "get_connection", fake_conn)
    monkeypatch.setattr(S, "gate_inputs", lambda *a: {"live": [], "shadow": [], "paired_days": []})
    monkeypatch.setattr(F, "gate_comparison", lambda *a, **kw: {"verdict": "GATE_HURTS", "ci_low": -2, "ci_high": upper, "live_settled": 300, "days": 10})
    monkeypatch.setattr(S, "picks_with_results", lambda *a, **kw: [])
    sent = []
    monkeypatch.setattr(T, "notify", lambda message, **kw: sent.append((message, kw)) or True)
    assert T.shadow_forward_milestones(tmp_path)["no_odds_cap"] == expected
    assert T.shadow_forward_milestones(tmp_path)["no_odds_cap"] is None
    assert len(sent) == 1 and sent[0][1]["audience"] == "primary"


def test_cap_dashboard_label():
    from pathlib import Path
    html = (Path(__file__).resolve().parents[2] / "Horse_Racing_Dashboard/static_template.html").read_text()
    assert "唔揀賠率 ≥3.0（EXP-20261212-03；撤回對照 由 2026-12-29 起停收）" in html
    assert "cap3 shadow 198 注 vs live 185 注同期" in html


def test_cap_board_uses_300_and_frozen_revert_verdict(tmp_path, monkeypatch, conn):
    from contextlib import contextmanager
    import tennis_wc.publish.telegram as T
    import tennis_wc.store.db as db
    import tennis_wc.select.sharp_forward as SF
    @contextmanager
    def fake_conn():
        yield conn
    monkeypatch.setenv('WC_FORWARD_BOARD_ROOT', str(tmp_path / 'board'))
    monkeypatch.setattr(db, 'get_connection', fake_conn)
    monkeypatch.setattr(S, 'picks_with_results', lambda *a, **kw: [])
    monkeypatch.setattr(SF, 'picks_with_results', lambda *a: [])
    def row(item):
        (tmp_path / T.FORWARD_STATE).write_text(json.dumps({'no_odds_cap:300': item}))
        T.publish_forward_board(tmp_path)
        rows = json.loads((tmp_path / 'board' / 'tennis.json').read_text())['tests']
        return next(r for r in rows if r['key'] == 'shadow_no_odds_cap')
    full = {'verdict': '建議撤回 cap3（等 Kelvin）', 'settled': 300, 'message': 'm',
            'comparison': {'live_settled': 300, 'ci_low': -2.0, 'ci_high': -1.0}}
    got = row(full)
    assert (got['minimum'], got['status'], got['verdict'], got['count']) == (300, 'decided', '建議撤回 cap3（等 Kelvin）', 300)
    # 舊格式（得 verdict）／同 CI 唔吻合：唔顯示判決
    for bad in ({'verdict': '建議撤回 cap3（等 Kelvin）'}, {**full, 'verdict': '保留'}):
        got = row(bad)
        assert got['status'] == 'error' and not got.get('verdict') and '凍結判決' in got['note']


def test_cap_send_failure_retries_the_frozen_message(tmp_path, monkeypatch, conn, caplog):
    monkeypatch.delenv("WC_TELEGRAM_DISABLE", raising=False)
    from contextlib import contextmanager
    import tennis_wc.publish.telegram as T
    import tennis_wc.store.db as db
    @contextmanager
    def fake_conn():
        yield conn
    monkeypatch.setattr(db, 'get_connection', fake_conn)
    monkeypatch.setattr(S, 'gate_inputs', lambda *a: {'live': [], 'shadow': [], 'paired_days': []})
    monkeypatch.setattr(F, 'gate_comparison', lambda *a, **kw: {'verdict': 'GATE_HURTS', 'ci_low': -2, 'ci_high': -1, 'live_settled': 300, 'days': 10})
    monkeypatch.setattr(S, 'picks_with_results', lambda *a, **kw: [])
    sent = []
    def fail(*args, **kwargs):
        item = json.loads((tmp_path / T.FORWARD_STATE).read_text())['no_odds_cap:300']
        assert item['notification_pending'] and 'sent_at' not in item
        sent.append(args[0])
        return len(sent) > 1
    monkeypatch.setattr(T, 'notify', fail)
    T.shadow_forward_milestones(tmp_path)
    monkeypatch.setattr(F, 'gate_comparison', lambda *a, **kw: {'verdict': 'UNDECIDED', 'ci_low': -1, 'ci_high': 1, 'live_settled': 350, 'days': 12})
    for _ in range(2):
        T.shadow_forward_milestones(tmp_path)
    item = json.loads((tmp_path / T.FORWARD_STATE).read_text())['no_odds_cap:300']
    assert len(sent) == 2 and sent[0] == sent[1]
    assert item['verdict'].startswith('建議撤回') and item['settled'] == 300 and item['sent_at']
    assert 'no_odds_cap' in caplog.text


def test_live_pool_preserves_original_selection(monkeypatch, conn):
    pool = [cand(1, 1, .4, 3.0), cand(2, 1, .2), cand(3, 2, .1)]
    monkeypatch.setattr(F, "candidates", lambda *args, **kw: pool)
    day = "2026-12-17"
    expected = F.choose([c for c in pool if c.odds < F.ODDS_CAP], set(), F.MAX_PER_DAY)
    rows = F.record(conn, day, "21:00", NOW, run_id="same")
    assert [r["prop_id"] for r in rows] == [c.prop_id for c in expected]


def test_pre_max20_uses_live_pool(monkeypatch, conn):
    pool = [cand(1, 1, .2001), cand(2, 1, .1), cand(3, 2, .2), cand(4, 3, .1, 3.0)]
    monkeypatch.setattr(F, "candidates", lambda *args, **kw: pool)
    rows = S.record(conn, "2026-12-17", "21:00", NOW)["pre_max20"]
    assert {r["prop_id"] for r in rows} == {1, 3}


def test_live_max20_milestones_once(tmp_path, monkeypatch, conn):
    from contextlib import contextmanager
    import tennis_wc.publish.telegram as T
    import tennis_wc.store.db as db
    @contextmanager
    def fake_conn():
        yield conn
    monkeypatch.setattr(db, "get_connection", fake_conn)
    cmp = {"live": {"settled": 600}, "roi_diff": .02, "ci_low": -.01, "ci_high": .05,
           "ece_shadow": .1, "ece_live": .2, "verdict": "保留", "verdict_note": "未分到，維持現狀"}
    monkeypatch.setattr(S, "live_max20_comparison", lambda c: cmp)
    sent = []
    monkeypatch.setattr(T, "notify", lambda msg, audience: sent.append((msg, audience)) or True)
    assert T.shadow_forward_milestones(tmp_path)["pre_max20"] == "保留"
    assert T.shadow_forward_milestones(tmp_path)["pre_max20"] is None
    assert any("未分到" in msg for msg, _ in sent)
    cmp.pop("verdict_note")
    cmp["live"]["settled"] = 2500
    cmp["verdict"] = "建議撤回"
    assert T.shadow_forward_milestones(tmp_path)["pre_max20"] == cmp["verdict"]
    assert T.shadow_forward_milestones(tmp_path)["pre_max20"] is None
    assert len([m for m, a in sent if "pre_max20" in m and a == "primary"]) == 2


def test_live_max20_paired_comparison_excludes_pending_day(monkeypatch, conn):
    def row(day, status, profit, prob):
        return {"match_date": day, "result_status": status, "unit_profit": profit, "model_prob": prob}
    inp = {"paired_days": ["2026-12-16", "2026-12-17", "2026-12-18"],
           "live": [row("2026-12-16", "LOST", -1, .6), row("2026-12-17", "PENDING", None, .5)],
           "shadow": [row("2026-12-16", "WON", 1, .6), row("2026-12-17", "WON", 1, .5),
                      row("2026-12-18", "LOST", -1, .4)]}
    monkeypatch.setattr(S, "gate_inputs", lambda *a: inp)
    F.ensure_schema(conn)
    for day in inp["paired_days"]:
        conn.execute("INSERT INTO featured_run_log VALUES (?,?,?,?)", (day, "21:00", day, day))
        conn.execute("INSERT INTO featured_rule_runs VALUES (?,?)", (day, F.MAX20_RULE))
    cmp = S.live_max20_comparison(conn)
    assert cmp["days"] == 2 and cmp["shadow"]["settled"] == 2 and cmp["live"]["settled"] == 1
    assert cmp["roi_diff"] == pytest.approx(-1)
    assert cmp["ece_shadow"] == pytest.approx(.4)
    assert cmp["verdict"] is None


@pytest.mark.parametrize("arm", ["cap3", "no_game_hcp", "max_disagree20"])
def test_legacy_comparison_keeps_old_live_baseline_after_switch(monkeypatch, conn, arm):
    old = {"match_date": "2026-12-15", "result_status": "WON", "unit_profit": 1.0}
    new = {"match_date": "2026-12-17", "result_status": "LOST", "unit_profit": -1.0}
    wrong = {"match_date": "2026-12-17", "result_status": "WON", "unit_profit": 9.0}
    new.update(run_label="21:00", run_id="new")
    wrong.update(run_label="21:00", run_id="new")
    monkeypatch.setattr(S, "_max20_runs", lambda c: {("2026-12-17", "21:00", "new")})
    monkeypatch.setattr(F, "picks_with_results", lambda *a, **kw: [old, wrong])
    monkeypatch.setattr(S, "picks_with_results", lambda *a, **kw: [new])
    monkeypatch.setattr(S, "paired_days", lambda *a: ["2026-12-17"])
    perf = S.real_arm_same_dates(conn, [old, new], arm)
    assert perf["settled"] == 2 and perf["pnl"] == 0


@pytest.mark.parametrize("live_profit,expected,confirmed", [(-1.0, "建議撤回", True), (1.0, "保留", False)])
def test_live_max20_final_point_verdict_and_ci(monkeypatch, conn, live_profit, expected, confirmed):
    days = [f"2026-12-{d:02}" for d in range(17, 27)]
    def row(day, profit):
        return {"match_date": day, "result_status": "WON" if profit > 0 else "LOST",
                "unit_profit": profit, "model_prob": .5}
    inp = {"paired_days": days, "live": [row(d, live_profit) for d in days for _ in range(250)],
           "shadow": [row(d, .0) for d in days]}
    monkeypatch.setattr(S, "gate_inputs", lambda *a: inp)
    F.ensure_schema(conn)
    for day in days:
        conn.execute("INSERT INTO featured_run_log VALUES (?,?,?,?)", (day, "21:00", day, day))
        conn.execute("INSERT INTO featured_rule_runs VALUES (?,?)", (day, F.MAX20_RULE))
    cmp = S.live_max20_comparison(conn)
    assert cmp["verdict"] == expected
    assert cmp["confirmed_worse"] is confirmed


@pytest.mark.parametrize("days,wins,n,expected", [
    (10, 4, 599, None), (10, 4, 600, "保留"), (9, 0, 600, "保留"),
    (10, 0, 600, "建議撤回"), (10, 10, 600, "保留"), (10, 4, 2500, "保留"),
])
def test_max20_requires_day_ci(monkeypatch, conn, days, wins, n, expected):
    dates = [f"2026-12-{i:02d}" for i in range(17, 17 + days)]
    def row(i, profit):
        return {"match_date": dates[i % days], "result_status": "WON" if profit > 0 else "LOST",
                "unit_profit": profit}
    inp = {"paired_days": dates, "live": [row(i, 1 if i % days < wins else -1) for i in range(n)],
           "shadow": [row(i, 0) for i in range(days)]}
    monkeypatch.setattr(S, "gate_inputs", lambda *a: inp)
    F.ensure_schema(conn)
    for day in dates:
        conn.execute("INSERT INTO featured_run_log VALUES (?,?,?,?)", (day, "21:00", day, day))
        conn.execute("INSERT INTO featured_rule_runs VALUES (?,?)", (day, F.MAX20_RULE))
    cmp = S.live_max20_comparison(conn)
    assert cmp["verdict"] == expected
    if n >= 600 and wins < days / 2 and expected == "保留":
        assert cmp["roi_diff"] < 0 and (cmp["ci_high"] is None or cmp["ci_high"] >= 0)
        assert "未分到" in cmp["verdict_note"]


def test_new_rule_and_rollback_use_same_frozen_pool(conn, monkeypatch):
    pool = [cand(1, 1, .2001, 2.0), cand(2, 1, .20, 1.9), cand(3, 2, .1, 2.1)]
    live = F.record(conn, "2026-12-17", "21:00", NOW, run_id="x", pool=pool)
    shadow = S.record(conn, "2026-12-17", "21:00", NOW, run_id="x", candidates=pool, complete_pool=pool)
    assert [(r["prop_id"], r["odds"], r["rule"]) for r in live] == [(2, 1.9, F.MAX20_RULE), (3, 2.1, F.MAX20_RULE)]
    assert [(r["prop_id"], r["odds"]) for r in shadow["pre_max20"]] == [(1, 2.0), (3, 2.1)]
    monkeypatch.setattr(F, "RULE", F.PRE_MAX20_RULE)
    restored = F.record(conn, "2026-12-18", "21:00", NOW, run_id="y", pool=[cand(4, 4, .21)])
    assert restored[0]["rule"] == F.PRE_MAX20_RULE and restored[0]["prop_id"] == 4


def test_verdict_frozen_before_notification_and_retry(tmp_path, monkeypatch, conn):
    from contextlib import contextmanager
    import tennis_wc.publish.telegram as T
    import tennis_wc.store.db as db

    @contextmanager
    def fake_conn():
        yield conn
    monkeypatch.setattr(db, "get_connection", fake_conn)
    cmp = {"live": {"settled": 600}, "roi_diff": -.01, "ci_low": -.1, "ci_high": .1, "verdict": "建議撤回"}
    calls = []
    def compare(_):
        calls.append(1)
        return cmp
    monkeypatch.setattr(S, "live_max20_comparison", compare)
    attempts = []
    def notify(message, audience):
        if "pre_max20" not in message:
            return False
        frozen = json.loads((tmp_path / T.FORWARD_STATE).read_text())["pre_max20:600"]
        assert frozen["verdict"] == "建議撤回" and frozen["notification_pending"]
        attempts.append(message)
        return len(attempts) > 1
    monkeypatch.setattr(T, "notify", notify)
    assert T.shadow_forward_milestones(tmp_path)["pre_max20"] == "建議撤回"
    cmp["verdict"] = "保留"
    assert T.shadow_forward_milestones(tmp_path)["pre_max20"] == "建議撤回"
    assert len(calls) == 2 and attempts[0] == attempts[1]


def test_paired_comparison_rejects_mixed_rule_day(conn, monkeypatch):
    F.ensure_schema(conn)
    for day, rule in (("2026-12-16", F.PRE_MAX20_RULE), ("2026-12-17", F.MAX20_RULE)):
        conn.execute("INSERT INTO featured_run_log VALUES (?,?,?,?)", (day, "21:00", day, day))
        conn.execute("INSERT INTO featured_rule_runs VALUES (?,?)", (day, rule))
    monkeypatch.setattr(S, "gate_inputs", lambda *a: {"paired_days": ["2026-12-16", "2026-12-17"], "live": [], "shadow": []})
    assert S.live_max20_comparison(conn)["paired_days"] == 1


@pytest.mark.parametrize("rule,day", [(F.MAX20_RULE, "2026-12-17"), (F.K253_RULE, F.K253_SINCE),
                                       (F.K253_ELO1_RULE, F.K253_SINCE)])
def test_publish_reuses_one_candidate_snapshot(monkeypatch, conn, rule, day):
    from contextlib import contextmanager
    import tennis_wc.publish.telegram as T
    import tennis_wc.store.db as db
    from tennis_wc.select import learning_seal

    @contextmanager
    def fake_conn():
        yield conn
    monkeypatch.setattr(db, "get_connection", fake_conn)
    monkeypatch.setattr(learning_seal, "seal_run", lambda *a: None)
    monkeypatch.setattr(S, "old_rule_series", lambda *a: [])
    monkeypatch.setattr(S, "gated_live_series", lambda *a: [])
    frozen = [cand(1, 1, .1, 2.0)]
    queries = []
    def candidates(*a, **kw):
        queries.append(1)
        return frozen if len(queries) == 1 else [cand(1, 1, .1, 1.9)]
    monkeypatch.setattr(F, "candidates", candidates)
    monkeypatch.setattr(F, "RULE", rule)
    monkeypatch.setattr(F, "main_tier", lambda *_: True)
    T.publish_featured(day, "21:00", main=False, send=False)
    assert len(queries) == 1
    live = conn.execute("SELECT prop_id, odds, run_id, featured_at FROM featured_picks").fetchone()
    assert live["prop_id"] == 1 and live["odds"] == 2.0 and live["run_id"]
    for arm in ("pre_max20", "cap3"):
        row = conn.execute("SELECT prop_id, odds, run_id, featured_at FROM featured_shadow_picks WHERE arm=?", (arm,)).fetchone()
        assert tuple(row) == tuple(live)


def test_2500_freezes_while_600_notification_fails(tmp_path, monkeypatch, conn):
    from contextlib import contextmanager
    import tennis_wc.publish.telegram as T
    import tennis_wc.store.db as db
    @contextmanager
    def fake_conn():
        yield conn
    monkeypatch.setattr(db, "get_connection", fake_conn)
    cmp = {"live": {"settled": 600}, "roi_diff": -.1, "ci_low": -.2, "ci_high": -.01, "verdict": "建議撤回"}
    monkeypatch.setattr(S, "live_max20_comparison", lambda c: cmp)
    monkeypatch.setattr(T, "notify", lambda message, audience: False)
    T.shadow_forward_milestones(tmp_path)
    cmp["live"]["settled"] = 2500
    T.shadow_forward_milestones(tmp_path)
    state = json.loads((tmp_path / T.FORWARD_STATE).read_text())
    assert state["pre_max20:600"]["settled"] == 600
    assert state["pre_max20:2500"]["settled"] == 2500
    assert state["pre_max20:600"]["notification_pending"]
    assert state["pre_max20:2500"]["notification_pending"]


def test_cap3_baseline_keeps_live_pick_before_actual_switch(monkeypatch, conn):
    day = "2026-12-16"
    old = {"match_date": day, "run_label": "21:00", "run_id": "old", "result_status": "WON", "unit_profit": 1.0}
    F.ensure_schema(conn)
    conn.execute("INSERT INTO featured_run_log VALUES (?,?,?,?)", (day, "21:00", "old", day))
    conn.execute("INSERT INTO featured_rule_runs VALUES (?,?)", ("old", F.PRE_MAX20_RULE))
    monkeypatch.setattr(F, "picks_with_results", lambda *a, **kw: [old])
    monkeypatch.setattr(S, "picks_with_results", lambda *a, **kw: [])
    assert S.real_arm_same_dates(conn, [old], "cap3")["settled"] == 1


@pytest.mark.parametrize("arm", ["no_data_gate", "no_odds_cap"])
def test_gate_pairs_prior_rule_on_nominal_switch_day(conn, arm):
    day = "2026-12-16"
    F.ensure_schema(conn)
    S.ensure_schema(conn)
    conn.execute("INSERT INTO featured_run_log VALUES (?,?,?,?)", (day, "21:00", "old", day))
    conn.execute("INSERT INTO featured_rule_runs VALUES (?,?)", ("old", F.PRE_MAX20_RULE))
    conn.execute("INSERT INTO featured_shadow_runs VALUES (?,?,?,?,?)", (arm, day, "21:00", "old", day))
    assert S.paired_days(conn, arm, day) == [day]


@pytest.mark.parametrize("first,second", [(F.PRE_MAX20_RULE, F.MAX20_RULE),
                                          (F.MAX20_RULE, F.PRE_MAX20_RULE)])
def test_mixed_rule_day_excluded_from_every_shadow_denominator(conn, monkeypatch, first, second):
    day = "2026-12-17"
    pool = [cand(1, 1, .1)]
    conn.execute("INSERT INTO prop_tracker VALUES (1, 'WON', NULL)")
    for label, rule in (("21:00", first), ("23:00", second)):
        monkeypatch.setattr(F, "RULE", rule)
        F.record(conn, day, label, NOW, run_id=label, pool=pool)
        S.record(conn, day, label, NOW, run_id=label, candidates=pool, complete_pool=pool)
    excluded = [{"day": day, "reason": "mixed_rule_day"}]
    for arm in S.ARMS:
        assert day not in S.paired_days(conn, arm, day)
        assert S.picks_with_results(conn, arm) == []
        inp = S.gate_inputs(conn, arm, day)
        assert inp["excluded_days"] == excluded
        assert inp["live"] == inp["shadow"] == inp["paired_days"] == []
        assert S.real_arm_same_dates(conn, [{"match_date": day}], arm)["settled"] == 0
    cmp = S.live_max20_comparison(conn)
    assert cmp["excluded_days"] == excluded
    assert cmp["paired_days"] == cmp["live"]["settled"] == cmp["shadow"]["settled"] == 0


def test_disabled_milestone_retries_after_enable(tmp_path, monkeypatch, conn):
    from contextlib import contextmanager
    import tennis_wc.publish.telegram as T
    import tennis_wc.store.db as db
    @contextmanager
    def fake_conn():
        yield conn
    monkeypatch.setattr(db, 'get_connection', fake_conn)
    monkeypatch.setattr(S, 'live_max20_comparison', lambda _: {
        'live': {'settled': 600}, 'roi_diff': -.01, 'ci_low': -.1,
        'ci_high': .1, 'verdict': '保留'})
    monkeypatch.setenv('WC_TELEGRAM_DISABLE', '1')
    T.shadow_forward_milestones(tmp_path)
    state = json.loads((tmp_path / T.FORWARD_STATE).read_text())
    assert state['pre_max20:600']['notification_pending'] is True
    assert 'sent_at' not in state['pre_max20:600']
    monkeypatch.delenv('WC_TELEGRAM_DISABLE')
    sent = []
    monkeypatch.setattr(T, 'notify', lambda message, audience: sent.append(message) or True)
    T.shadow_forward_milestones(tmp_path)
    state = json.loads((tmp_path / T.FORWARD_STATE).read_text())
    assert state['pre_max20:600']['notification_pending'] is False
    assert state['pre_max20:600']['sent_at'] and sent


def test_cross_date_unique_conflicts_are_not_reported_as_added(conn, monkeypatch):
    monkeypatch.setattr(F, "RULE", F.PRE_MAX20_RULE)
    pool = [cand(1, 1, 0.1), cand(2, 2, 0.1)]
    monkeypatch.setattr(F, "candidates", lambda *a, **kw: pool)
    assert len(F.record(conn, "2026-11-07", "21:00", NOW)) == 2
    shadow = S.record(conn, "2026-11-07", "21:00", NOW, candidates=pool)
    assert len(shadow["cap3"]) == 2
    next_pool = [cand(1, 3, 0.1), cand(3, 2, 0.1), cand(4, 4, 0.1)]
    monkeypatch.setattr(F, "candidates", lambda *a, **kw: next_pool)
    assert [r["prop_id"] for r in F.record(conn, "2026-11-08", "21:00", NOW)] == [4]
    new = S.record(conn, "2026-11-08", "21:00", NOW, candidates=next_pool)
    assert [r["prop_id"] for r in new["cap3"]] == [4]
    assert all(r["prop_id"] == 4 for rows in new.values() for r in rows)
    assert F.record(conn, "2026-11-08", "09:00", NOW) == []
    assert all(not rows for rows in S.record(conn, "2026-11-08", "09:00", NOW, candidates=next_pool).values())


def test_shadow_verdict_frozen_at_first_milestone(tmp_path, monkeypatch, conn):
    """第九輪 3-forward 第 5 項：通知失敗之後再結算嘅注，唔准改 250／600 嘅判決。"""
    from contextlib import contextmanager
    import tennis_wc.publish.telegram as T
    import tennis_wc.select.sharp_forward as SF
    import tennis_wc.store.db as db

    @contextmanager
    def fake_conn():
        yield conn
    def rows(wins, total):
        return [{"prop_id": i, "match_date": "2026-11-07", "result_status": "WON" if i < wins else "LOST",
                 "unit_profit": 1.0 if i < wins else -1.0} for i in range(total)]
    now = {"rows": rows(105, 250), "ok": False}
    monkeypatch.setenv("WC_FORWARD_BOARD_ROOT", str(tmp_path / "board"))
    monkeypatch.setattr(db, "get_connection", fake_conn)
    monkeypatch.setattr(S, "picks_with_results", lambda c, arm, **kw: now["rows"] if arm == "cap3" else [])
    monkeypatch.setattr(F, "picks_with_results", lambda *a, **kw: [])
    monkeypatch.setattr(SF, "picks_with_results", lambda c: [])
    sent = []
    monkeypatch.setattr(T, "notify", lambda message, audience: sent.append(message) or now["ok"])

    def board():
        T.publish_forward_board(tmp_path)
        tests = json.loads((tmp_path / "board" / "tennis.json").read_text())["tests"]
        return next(t for t in tests if t["key"] == "shadow_cap3")

    assert T.shadow_forward_milestones(tmp_path)["cap3"] == "REJECT"
    now.update(rows=rows(115, 260), ok=True)
    assert F.forward_verdict(F.performance(now["rows"])) == "CONTINUE_TO_600"
    assert T.shadow_forward_milestones(tmp_path)["cap3"] == "REJECT"
    assert len(sent) == 2 and sent[0] == sent[1] and T.shadow_forward_milestones(tmp_path)["cap3"] is None
    state = json.loads((tmp_path / T.FORWARD_STATE).read_text())["cap3:250"]
    assert state["settled"] == len(state["sample"]) == 250 and state["performance"]["roi"] == pytest.approx(-.16)
    shown = board()   # 終判凍結：只用凍結內容，唔再讀最新帳
    assert (shown["verdict"], shown["status"], shown["count"]) == ("REJECT", "stop", 250)
    assert shown["roi"] == pytest.approx(-.16) and "260" not in shown["note"]

    now["rows"] = rows(455, 600)
    assert T.shadow_forward_milestones(tmp_path)["cap3"] is None
    now["rows"] = rows(420, 750)
    assert F.forward_verdict(F.performance(now["rows"])) == "ELIGIBLE_FOR_RELEASE_REVIEW"
    assert T.shadow_forward_milestones(tmp_path)["cap3"] is None
    assert board()["verdict"] == "REJECT" and board()["roi"] == pytest.approx(-.16)
    assert "cap3:600" not in json.loads((tmp_path / T.FORWARD_STATE).read_text())

    # 舊 state 冇樣本同訊息：唔重發、唔重判、唔改 state；總板顯示「舊格式，未能重驗」，唔當判決。
    legacy = {"cap3:600": {"verdict": "NOT_PROVEN", "settled": 601, "sent_at": "x"}}
    (tmp_path / T.FORWARD_STATE).write_text(json.dumps(legacy))
    assert T.shadow_forward_milestones(tmp_path)["cap3"] is None
    shown = board()
    assert shown["status"] == "error" and not shown.get("verdict") and "舊格式，未能重驗" in shown["note"]
    assert json.loads((tmp_path / T.FORWARD_STATE).read_text()) == legacy


def test_pending_frozen_verdict_that_does_not_recompute_is_never_sent(tmp_path, monkeypatch, conn):
    """只有「有效」先可以通知：待發判決同凍結 CI 重算唔吻合，唔發、唔改 state。"""
    from contextlib import contextmanager
    import tennis_wc.publish.telegram as T
    import tennis_wc.store.db as db

    @contextmanager
    def fake_conn():
        yield conn
    monkeypatch.setattr(db, "get_connection", fake_conn)
    monkeypatch.setattr(S, "picks_with_results", lambda c, arm, **kw: [])
    monkeypatch.setattr(S, "gate_inputs", lambda *a: {"live": [], "shadow": [], "paired_days": []})
    sent = []
    monkeypatch.setattr(T, "notify", lambda message, **kw: sent.append(message) or True)
    state = {"cap3:250": {"verdict": "ELIGIBLE_FOR_RELEASE_REVIEW", "settled": 250, "sample": [[1, "WON", 1.0]] * 250,
                          "message": "m", "notification_pending": True,
                          "performance": {"settled": 250, "ci_low": -0.1, "ci_high": 0.1}}}
    (tmp_path / T.FORWARD_STATE).write_text(json.dumps(state))
    assert T.shadow_forward_milestones(tmp_path)["cap3"] is None
    assert not sent and json.loads((tmp_path / T.FORWARD_STATE).read_text()) == state


def test_shadow_terminal_is_per_arm_and_bad_state_isolated(tmp_path, monkeypatch):
    """只有 cap3 嘅 250 注判決終止；壞資料唔可以阻斨其他里程碑。"""
    import tennis_wc.publish.telegram as T
    calls = []
    monkeypatch.setattr(T, '_send_frozen', lambda path, state, key, spec: calls.append(key))
    T._send_shadow(tmp_path, {'no_game_hcp:250': {'verdict': 'REJECT'}}, 'no_game_hcp')
    assert calls == ['no_game_hcp:250', 'no_game_hcp:600']
    calls.clear()
    T._send_shadow(tmp_path, {'cap3:250': ['壞資料']}, 'cap3')
    assert calls == ['cap3:250', 'cap3:600']


def test_frozen_shadow_rejects_bad_samples_and_inverted_ci():
    fv = F.frozen_core()
    record = {'verdict': 'ELIGIBLE_FOR_RELEASE_REVIEW', 'settled': 250,
              'sample': [[i, 'WON', 1.0] for i in range(250)], 'message': 'm',
              'performance': F.performance([{'result_status': 'WON', 'unit_profit': 1.0} for _ in range(250)])}
    assert fv.check(record, F.shadow_spec(250)).valid
    assert not fv.check({**record, 'sample': [None] * 250}, F.shadow_spec(250)).valid
    assert not fv.check({**record, 'performance': {'settled': 250, 'ci_low': .2, 'ci_high': -.03}}, F.shadow_spec(250)).valid
    cap = {'verdict': '保留', 'settled': 300, 'message': 'm',
           'comparison': {'live_settled': 300, 'ci_low': .2, 'ci_high': -.03}}
    assert not fv.check(cap, F.cap3_spec()).valid


def test_frozen_shadow_rejects_contradictory_or_duplicate_samples():
    rows = [{'prop_id': i, 'result_status': 'LOST', 'unit_profit': -1.0} for i in range(250)]
    perf = F.performance(rows)
    result = {'settled': 250, 'sample': [[r['prop_id'], r['result_status'], r['unit_profit']] for r in rows],
              'performance': perf, 'verdict': F.forward_verdict(perf), 'message': '測試'}
    fv = F.frozen_core()
    assert fv.check(result, F.shadow_spec(250)).valid
    bad = {**result, 'performance': {**perf, 'ci_low': .1, 'ci_high': .2}, 'verdict': 'ELIGIBLE_FOR_RELEASE_REVIEW'}
    assert not fv.check(bad, F.shadow_spec(250)).valid
    duplicate = {**result, 'sample': [result['sample'][0]] * 250}
    assert not fv.check(duplicate, F.shadow_spec(250)).valid


def test_interim_reject_does_not_stop_nonterminal_arm(tmp_path, monkeypatch, conn):
    import tennis_wc.publish.telegram as T
    import tennis_wc.select.sharp_forward as SF
    import tennis_wc.store.db as db
    from contextlib import contextmanager
    @contextmanager
    def fake_conn():
        yield conn
    monkeypatch.setenv('WC_FORWARD_BOARD_ROOT', str(tmp_path / 'board'))
    monkeypatch.setattr(db, 'get_connection', fake_conn)
    monkeypatch.setattr(F, 'picks_with_results', lambda c, **kw: [])
    monkeypatch.setattr(SF, 'picks_with_results', lambda c: [])
    rows = [{'prop_id': i, 'match_date': '2026-11-07', 'result_status': 'WON' if i < 105 else 'LOST', 'unit_profit': 1.0 if i < 105 else -1.0} for i in range(250)]
    monkeypatch.setattr(S, 'picks_with_results', lambda c, arm, **kw: rows)
    import dataclasses   # 量中期判決唔終止；K253 已停 max_disagree20（總板標已停另有測試），呢度用未停版本
    monkeypatch.setitem(S.ARMS, 'max_disagree20', dataclasses.replace(S.ARMS['max_disagree20'], stopped_since=None))
    perf = F.performance(rows)
    state = {'max_disagree20:250': {'settled': 250, 'sample': [[r['prop_id'], r['result_status'], r['unit_profit']] for r in rows], 'performance': perf, 'verdict': F.forward_verdict(perf), 'message': '測試'}}
    (tmp_path / T.FORWARD_STATE).write_text(json.dumps(state))
    T.publish_forward_board(tmp_path)
    board = json.loads((tmp_path / 'board' / 'tennis.json').read_text())['tests']
    row = next(r for r in board if r['key'] == 'shadow_max_disagree20')
    assert row['status'] == 'collecting' and row.get('verdict') != 'REJECT'
    rows.extend({'prop_id': i, 'match_date': '2026-11-08', 'result_status': 'WON', 'unit_profit': 1.0} for i in range(250, 380))
    T.publish_forward_board(tmp_path)
    board = json.loads((tmp_path / 'board' / 'tennis.json').read_text())['tests']
    row = next(r for r in board if r['key'] == 'shadow_max_disagree20')
    assert row['count'] == 250 and row['roi'] == perf['roi']
    # 中期判決唔係終判：row 標 interim，健康報告照顯示中期判決＋最新 380 注
    assert row['status'] == 'collecting' and row.get('interim') is True
    assert '250 注中期判決 REJECT' in row['note'] and '最新 380 注' in row['note']


def test_rescheduled_match_does_not_consume_new_day_slots(conn):
    old = [cand(1, 1, .19)]
    F.record(conn, '2026-11-07', '21:00', NOW, pool=old)
    S.record(conn, '2026-11-07', '21:00', NOW, candidates=old)
    pool = [cand(100, 1, .19)] + [cand(i, i, .1) for i in range(2, 12)]
    live = F.record(conn, '2026-11-08', '21:00', NOW, pool=pool)
    shadow = S.record(conn, '2026-11-08', '21:00', NOW, candidates=pool)['cap3']
    assert len(live) == len(shadow) == 10
    assert [r['rank'] for r in live] == list(range(1, 11))
    assert [r['rank'] for r in shadow] == list(range(1, 11))
    assert F.record(conn, '2026-11-08', '23:00', NOW, pool=pool) == []
    assert S.record(conn, '2026-11-08', '23:00', NOW, candidates=pool)['cap3'] == []


# ---- 有爭議賽果：shadow 同同期正式精選剔同一批（match 5、6 兩個來源勝方唔同）
DISPUTED = (5, 6)


def _disputed_db(conn, shadow_n):
    F.ensure_schema(conn)
    S.ensure_schema(conn)
    day = "2026-11-07"
    conn.executemany("INSERT INTO matches VALUES (?, 1, 2, NULL)", [(i,) for i in range(1, shadow_n + 1)])
    for m in DISPUTED:
        conn.execute("INSERT INTO match_results (match_id, winner_player_id, source_provider) VALUES (?, 1, 'a')", (m,))
        conn.execute("INSERT INTO match_results (match_id, winner_player_id, source_provider) VALUES (?, 2, 'b')", (m,))
    for i in range(1, shadow_n + 1):
        conn.execute("INSERT INTO prop_tracker VALUES (?, 'WON', NULL)", (i,))
        conn.execute("INSERT INTO featured_shadow_picks (arm, prop_id, match_id, match_date, rank, run_label, market_key, "
                     "selection, start_time_utc, odds, featured_at) VALUES ('cap3', ?, ?, ?, ?, '21:00', 'k', 'A', "
                     "'2026-11-07T01:00:00Z', 2.0, 't')", (i, i, day, i))
    for pid, match_id, status in ((1001, 5, "WON"), (1002, 6, "WON"), (1003, 7, "LOST")):
        conn.execute("INSERT INTO prop_tracker VALUES (?, ?, NULL)", (pid, status))
        conn.execute("INSERT INTO featured_picks (prop_id, match_id, match_date, rank, run_label, market_key, selection, "
                     "start_time_utc, odds, featured_at) VALUES (?, ?, ?, 1, '21:00', 'k', 'A', 't', 2.0, 't')",
                     (pid, match_id, day))
    conn.commit()


def _milestones_and_board(tmp_path, monkeypatch, conn):
    from contextlib import contextmanager
    import tennis_wc.publish.telegram as T
    import tennis_wc.select.sharp_forward as SF
    import tennis_wc.store.db as db

    @contextmanager
    def fake_conn():
        yield conn
    monkeypatch.setattr(db, "get_connection", fake_conn)
    monkeypatch.setattr(S, "ARMS", {"cap3": S.ARMS["cap3"]})
    monkeypatch.setattr(SF, "picks_with_results", lambda c: [])
    monkeypatch.setenv("WC_FORWARD_BOARD_ROOT", str(tmp_path / "board"))
    sent = []
    monkeypatch.setattr(T, "notify", lambda message, audience: sent.append(message) or True)
    out = T.shadow_forward_milestones(tmp_path)
    T.publish_forward_board(tmp_path)
    board = json.loads((tmp_path / "board" / "tennis.json").read_text())["tests"]
    state_path = tmp_path / T.FORWARD_STATE
    state = json.loads(state_path.read_text()) if state_path.exists() else {}
    return out, next(t for t in board if t["key"] == "shadow_cap3"), state, sent


def test_shared_function_returns_same_disputed_batch_for_both_sides(conn):
    _disputed_db(conn, 10)
    shadow = S.picks_with_results(conn, "cap3", read_only=True)
    real = F.picks_with_results(conn, read_only=True)
    assert sorted(r["match_id"] for r in S.disputed_picks(conn, shadow)) == list(DISPUTED)
    assert sorted(r["match_id"] for r in S.disputed_picks(conn, real)) == list(DISPUTED)
    baseline = S.real_arm_same_dates(conn, shadow, "cap3")
    assert (baseline["settled"], baseline["roi"]) == (1, -1.0)
    assert [x["prop_id"] for x in baseline["disputed_exclusion"]["excluded"]] == [1001, 1002]
    # 正式帳本唔郁
    assert conn.execute("SELECT COUNT(*) FROM prop_tracker WHERE result_status='WON'").fetchone()[0] == 12


def test_disputed_results_excluded_before_250_freeze_and_recorded(tmp_path, monkeypatch, conn):
    _disputed_db(conn, 252)
    out, row, state, sent = _milestones_and_board(tmp_path, monkeypatch, conn)
    frozen = state["cap3:250"]
    assert out["cap3"] == "ELIGIBLE_FOR_RELEASE_REVIEW"
    assert frozen["settled"] == frozen["performance"]["settled"] == len(frozen["sample"]) == 250
    assert {x[0] for x in frozen["sample"]}.isdisjoint(DISPUTED)
    record = frozen["disputed_exclusion"]
    assert record["reason"] == "conflicting_result"
    assert [x["prop_id"] for x in record["excluded"]] == list(DISPUTED)
    assert (record["settled_before"], record["settled_after"]) == (252, 250)
    assert frozen["baseline"]["settled"] == 1
    assert F.frozen_core().check(frozen, F.shadow_spec(250)).valid
    assert row["count"] == 250 and any("252→250" in m for m in sent)


def test_under_250_after_exclusion_is_not_frozen(tmp_path, monkeypatch, conn):
    _disputed_db(conn, 251)   # 剔前 251，剔後 249
    out, row, state, sent = _milestones_and_board(tmp_path, monkeypatch, conn)
    assert out["cap3"] is None and "cap3:250" not in state and not sent
    assert row["count"] == 249


def test_missing_match_results_errors_and_does_not_freeze(tmp_path, monkeypatch, conn, caplog):
    _disputed_db(conn, 260)
    conn.execute("DROP TABLE match_results")
    out, row, state, sent = _milestones_and_board(tmp_path, monkeypatch, conn)
    assert out["cap3"] is None and "cap3:250" not in state and not sent
    assert row["status"] == "error" and "爭議賽果讀唔到" in row["note"]
    assert "shadow verdict not frozen" in caplog.text
    with pytest.raises(S.DisputeCheckUnavailable):
        S.disputed_picks(conn, [])


def test_existing_frozen_verdict_is_not_rewritten(tmp_path, monkeypatch, conn):
    import tennis_wc.publish.telegram as T
    _disputed_db(conn, 252)
    rows = [{"prop_id": i, "result_status": "WON", "unit_profit": 1.0} for i in range(1, 253)]
    perf = F.performance(rows)
    old = {"cap3:250": {"verdict": F.forward_verdict(perf), "settled": 252, "performance": perf,
                        "sample": [[r["prop_id"], "WON", 1.0] for r in rows], "message": "舊",
                        "notification_pending": False}}
    (tmp_path / T.FORWARD_STATE).write_text(json.dumps(old))
    _, _, state, sent = _milestones_and_board(tmp_path, monkeypatch, conn)
    assert state == old and not sent



@pytest.mark.parametrize("failed", [False, True])
def test_cap3_final_keeps_legacy_comparison_and_reports_observed_state_failures(tmp_path, monkeypatch, conn, failed):
    _disputed_db(conn, 251)  # 剔爭議後 249 注，舊日冇輪次紀錄
    day = F.K253_SINCE
    S.record(conn, "2026-12-28", "21:00", NOW, candidates=[], run_id="legacy", state=False)
    for run_id in ("first", "first", "second"):
        S.record(conn, day, "21:00", NOW, candidates=[], run_id=run_id, state=False if failed else {})
    S.record(conn, day, "23:00", NOW, candidates=[], run_id="recovered", state={})
    assert not conn.execute("SELECT 1 FROM featured_shadow_picks WHERE arm='cap3' AND match_date=?", (day,)).fetchone()
    assert len(S.record(conn, "2026-12-30", "21:00", NOW, candidates=[cand(999, 999, 0.1)],
                        run_id="final", state={})["cap3"]) == 1
    conn.execute("INSERT INTO prop_tracker VALUES (999, 'WON', NULL)")
    conn.commit()

    _, _, state, sent = _milestones_and_board(tmp_path, monkeypatch, conn)
    message, = sent
    assert "同期舊現役規則：1 注｜中 0｜ROI -100.0%" in message
    if failed:
        assert "有 2 輪狀態讀唔到，同期對照可能唔齊" in message
    else:
        assert "輪狀態讀唔到" not in message
    assert state["cap3:250"]["message"] == message


def test_max20_board_shows_interim_until_final(tmp_path, monkeypatch, conn):
    from contextlib import nullcontext
    from tennis_wc.publish import telegram
    from tennis_wc.store import db
    monkeypatch.setattr(db, 'get_connection', lambda: nullcontext(conn))
    monkeypatch.setenv('WC_FORWARD_BOARD_ROOT', str(tmp_path / 'board'))
    state = {}
    for count, checkpoint in ((599, None), (600, S.LIVE_MAX20_INTERIM),
                              (S.LIVE_MAX20_FINAL - 1, S.LIVE_MAX20_INTERIM),
                              (S.LIVE_MAX20_FINAL, S.LIVE_MAX20_FINAL)):
        monkeypatch.setattr(S, 'live_max20_comparison', lambda conn: {'live': {'settled': count}})
        if checkpoint:
            state[F.max20_state_key(checkpoint)] = {'settled': checkpoint, 'verdict': '保留'}
        (tmp_path / telegram.FORWARD_STATE).write_text(json.dumps(state))
        telegram.publish_forward_board(tmp_path)
        rows = json.loads((tmp_path / 'board/tennis.json').read_text())['tests']
        row = next(row for row in rows if row['key'] == 'shadow_pre_max20')
        assert row['count'] == count
        assert bool(row.get('interim')) == (checkpoint == S.LIVE_MAX20_INTERIM)
        if checkpoint:
            assert row['verdict'] == '保留'
        if checkpoint == S.LIVE_MAX20_INTERIM:
            assert '600 注中期判決' in row['note'] and row['verdict'] in row['note']
        if checkpoint == S.LIVE_MAX20_FINAL:
            assert row['status'] == 'decided'
