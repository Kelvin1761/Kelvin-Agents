"""K253 第 2／3／5 點：一條揀注規則（加級別限制）、前向測試減到三個、UTR／ITF 唔抓唔定價。

全部係合成資料，唔讀真 DB。
"""
from __future__ import annotations

import dataclasses
import json
import sqlite3
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone

import pytest

from conftest import complete_pick_evidence, configure_test_db

import tennis_wc.select.featured as F
import tennis_wc.select.featured_shadow as S

NOW = datetime(2026, 12, 29, 10, 0, tzinfo=timezone.utc)

# (tournament id, 名, level)：level None = 冇 tournament_levels 行，靠名判斷
TOURNAMENTS = [
    (1, "WTA Brisbane", None),          # 巡迴賽（資格賽用 round Q1）
    (2, "ITF W15 Cairo", None),         # ITF
    (3, "UTR Pro Series", None),        # UTR
    (4, "Colina", "WTA_125"),           # WTA125
    (5, "801-2026", "UNKNOWN"),         # 只得內部編號：級別未明
    (6, "United Cup", None),            # 團體賽
    (7, "Challenger Prague", None),     # 挑戰賽
    (8, "Utrecht", None),               # 名入面有字母 UTR，但唔係 UTR 賽事
    (9, "Mystery Open", "ITF_W35"),     # level 寫明 ITF
    (10, "1038-2026", "UNKNOWN"),
    (11, "504-2026", None),
    (12, "9999-2026", "UNKNOWN"),
]


@pytest.fixture
def db(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    from tennis_wc.store.db import get_connection
    from tennis_wc.store.migrations import init_db

    init_db()
    c = get_connection()
    c.executemany("INSERT INTO players (id,name,tour,source_provider,created_at,updated_at) VALUES (?,?,'WTA','t','now','now')",
                  [(1, "Ann"), (2, "Bea")])
    for tid, name, level in TOURNAMENTS:
        c.execute("INSERT INTO tournaments (id,name,tour,external_id,source_provider,created_at,updated_at) "
                  "VALUES (?,?,'WTA',?,'t','now','now')", (tid, name, f"x{tid}"))
        if level:
            c.execute("INSERT INTO tournament_levels (tournament_id,tour,level,source_provider,raw_response_id,created_at,updated_at) "
                      "VALUES (?,'WTA',?,'t',0,'now','now')", (tid, level))
        c.execute("INSERT INTO matches (id,provider_match_id,tour,match_date,tournament_id,player_a_id,player_b_id,"
                  "round,source_provider,created_at,updated_at,start_time_utc) "
                  "VALUES (?,?,'WTA','2026-12-30',?,1,2,?,'t','now','now','2026-12-30T01:00:00Z')",
                  (tid, f"m{tid}", tid, "Q1" if tid == 1 else "R1"))
    c.commit()
    yield c
    c.close()


def cand(prop_id, match_id, edge=0.1, odds=2.0):
    return F.Candidate(prop_id=prop_id, match_id=match_id, market_key="first_set_winner_1", selection="A",
                       match_label=f"M{match_id}", start_time_utc="2026-12-30T01:00:00Z",
                       odds=odds, edge=edge, ev=0.05, model_prob=0.5, frozen_evidence_json=complete_pick_evidence())


# ---------------------------------------------------------------- 第 2 點：一條揀注規則

def test_k253_rule_keeps_only_main_tiers(db, monkeypatch):
    monkeypatch.setattr(F, "RULE", F.K253_RULE)
    pool = [cand(tid, tid) for tid, _, _ in TOURNAMENTS]
    kept = {c.match_id for c in F.rule_pool(db, pool, "2026-12-30")}
    # 巡迴賽資格賽、WTA125、團體賽、挑戰賽唔會被剔；UTR／ITF／級別未明唔揀
    assert kept == {1, 4, 5, 6, 7, 10, 11}


def test_k253_thresholds_unchanged_and_apply_on_every_date(db, monkeypatch):
    monkeypatch.setattr(F, "RULE", F.K253_RULE)
    pool = [cand(1, 1, edge=0.20, odds=2.99), cand(2, 1, edge=0.2001), cand(3, 1, odds=3.0)]
    assert [c.prop_id for c in F.rule_pool(db, pool, "2026-12-30")] == [1]
    # 生效日前重跑舊日：賠率上限仍按舊規則日期。
    assert [c.prop_id for c in F.rule_pool(db, pool, "2026-12-05")] == [1, 3]
    assert (F.ODDS_CAP, F.MAX_DISAGREEMENT, F.MAX_PER_DAY, F.MIN_DATA_QUALITY) == (3.0, 0.20, 10, 0.65)


@pytest.mark.parametrize("rule", F.K253_RULES)
def test_new_rule_has_no_daily_cap_but_older_days_keep_ten(db, monkeypatch, rule):
    monkeypatch.setattr(F, "RULE", rule)
    pool = [cand(i, i, edge=0.05 + i / 1000) for i in range(1, 26)]
    assert F.daily_cap("2026-12-28") == 10 and F.daily_cap(F.K253_SINCE) is None
    assert len(F.choose(pool, set(), F.daily_cap(F.K253_SINCE))) == 25
    assert len(F.choose(pool, set(), F.daily_cap("2026-12-28"))) == 10
    # 一場一注照舊，已出過嘅場次唔再出
    assert len(F.choose(pool + [cand(99, 1, edge=0.19)], {2}, None)) == 24
    assert F.count_label(12, F.K253_SINCE) == "12 注" and F.count_label(3, "2026-12-28") == "3／10 注"


@pytest.mark.parametrize("rule", F.K253_RULES)
def test_record_takes_every_qualifier_across_passes(db, monkeypatch, rule):
    monkeypatch.setattr(F, "RULE", rule)
    monkeypatch.setattr(F, "main_tier", lambda *a: True)
    db.execute("UPDATE matches SET match_date = date(match_date, '+' || (id * 3) || ' days')")  # 唔同日先係唔同場（I589）
    first = F.record(db, F.K253_SINCE, "21:00", pool=[cand(i, i) for i in range(1, 16)])
    more = F.record(db, F.K253_SINCE, "23:00", pool=[cand(i, i) for i in range(1, 19)])
    assert (len(first), len(more)) == (15, 3) and more[-1]["rank"] == 18


def test_legacy_rules_are_untouched():
    # conftest 釘咗 MAX20_RULE：冇級別限制（唔讀 DB），賠率上限照按日子
    pool = [cand(1, 99, odds=3.5), cand(2, 98, edge=0.3)]
    assert [c.prop_id for c in F.rule_pool(None, pool, "2026-12-05")] == [1]
    assert F.rule_pool(None, pool, "2026-12-14") == []


def test_k253_is_a_new_series_counted_from_zero(db, monkeypatch):
    monkeypatch.setattr(F, "RULE", F.K253_RULE)
    added = F.record(db, "2026-12-30", "21:00", NOW, pool=[cand(10, 2, edge=0.15), cand(11, 4)])   # 10 = ITF，只因級別被剔
    assert [r["prop_id"] for r in added] == [11] and added[0]["rule"] == F.K253_RULE
    run_rules = {r[0] for r in db.execute("SELECT rule FROM featured_rule_runs")}
    assert run_rules == {F.K253_RULE}
    assert F.K253_RULE not in (F.PRE_MAX20_RULE, F.MAX20_RULE, F.ELO2_RULE) and F.max20_active()
    assert F.max20_state_key(600) == f"{F.K253_RULE}:pre_max20:600"
    perf = {**F.performance([]), "settled": 2, "roi": 0.1}
    card = F.telegram_message("2026-12-30", [], kind="main", perf=F.performance([]), elo2_perf=perf)
    assert "只揀巡迴賽／WTA125／挑戰賽" in card and "新揀注規則（K253）（由零計）：2 注" in card
    old = {**F.performance([]), "settled": 253, "ci_low": -0.2, "ci_high": -0.01}
    state = {"250": {"verdict": "REJECT"}}                     # 舊規則判決唔可以掛落新規則頁尾
    card = F.telegram_message("2026-12-30", [], kind="main", perf=old, elo2_perf=perf, state=state)
    assert "前向判決" not in card and "未證實賺錢" in card


# ---------------------------------------------------------------- 第 3 點：前向測試減到三個

@pytest.fixture
def mem():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.execute("CREATE TABLE prop_tracker (id INTEGER PRIMARY KEY, result_status TEXT, actual_value REAL)")
    c.execute("CREATE TABLE matches (id INTEGER PRIMARY KEY, player_a_id INTEGER, player_b_id INTEGER, match_date TEXT)")
    c.execute("CREATE TABLE match_results (id INTEGER PRIMARY KEY, match_id INTEGER, winner_player_id INTEGER, "
              "source_provider TEXT, score_json TEXT, created_at TEXT)")
    return c


def test_stopped_arms_write_nothing_from_k253_day(mem):
    stopped = {"no_odds_cap", "no_game_hcp", "max_disagree20", "no_data_gate"}
    assert {a.name for a in S.ARMS.values() if a.stopped_since} == stopped
    assert all(S.ARMS[a].stopped_since == F.K253_SINCE for a in stopped)
    assert S.ARMS["pre_max20"].stopped_since is None and S.ARMS["pre_max20"].stop_after is None
    pool = [cand(1, 1), cand(2, 2)]
    before = S.record(mem, "2026-12-28", "21:00", NOW, candidates=pool, complete_pool=pool)
    assert before["no_game_hcp"] and before["max_disagree20"]
    after = S.record(mem, F.K253_SINCE, "21:00", NOW, candidates=[cand(3, 3)], complete_pool=[cand(3, 3)])
    assert all(after[a] == [] for a in stopped)
    runs = {r[0] for r in mem.execute("SELECT arm FROM featured_shadow_runs WHERE match_date=?", (F.K253_SINCE,))}
    assert runs.isdisjoint(stopped)    # 冇輪次紀錄 = 唔會變成配對日
    kept = mem.execute("SELECT COUNT(*) FROM featured_shadow_picks WHERE arm='no_game_hcp'").fetchone()[0]
    assert kept == 2                   # 舊帳保留


def _cap3_rows(conn, n, *, pending=0, disputed=()):
    S.ensure_schema(conn)
    for i in range(1, n + pending + 1):
        conn.execute("INSERT INTO matches VALUES (?, 1, 2, NULL)", (1000 + i,))
        conn.execute("INSERT INTO prop_tracker VALUES (?, ?, NULL)", (1000 + i, "WON" if i <= n else "PENDING"))
        conn.execute("INSERT INTO featured_shadow_picks (arm, prop_id, match_id, match_date, rank, run_label, market_key, "
                     "selection, start_time_utc, odds, featured_at) VALUES ('cap3', ?, ?, '2026-11-07', ?, '21:00', 'k', "
                     "'A', '2026-11-07T01:00:00Z', 2.0, 't')", (1000 + i, 1000 + i, i))
    for m in disputed:
        conn.execute("INSERT INTO match_results (match_id, winner_player_id, source_provider) VALUES (?, 1, 'a')", (m,))
        conn.execute("INSERT INTO match_results (match_id, winner_player_id, source_provider) VALUES (?, 2, 'b')", (m,))
    conn.commit()


def test_cap3_counts_pending_and_drops_disputed_before_stopping(mem):
    # 248 已結算＋1 未結算 = 249：仲爭 1 注
    _cap3_rows(mem, 248, pending=1)
    added = S.record(mem, "2026-12-30", "21:00", NOW, candidates=[cand(i, i, edge=i / 100) for i in range(1, 6)])
    assert [r["prop_id"] for r in added["cap3"]] == [5]
    again = S.record(mem, "2026-12-31", "21:00", NOW, candidates=[cand(9, 9)])
    assert again["cap3"] == []


def test_cap3_disputed_results_do_not_count_towards_250(mem):
    _cap3_rows(mem, 250, disputed=(1001, 1002))   # 剔爭議後得 248
    added = S.record(mem, "2026-12-30", "21:00", NOW, candidates=[cand(i, i, edge=i / 100) for i in range(1, 6)])
    assert len(added["cap3"]) == 2


def _board(tmp_path, monkeypatch, mem, cap3_rows=()):
    import tennis_wc.publish.telegram as T
    import tennis_wc.select.sharp_forward as SF
    import tennis_wc.store.db as db

    @contextmanager
    def fake_conn():
        yield mem
    monkeypatch.setenv("WC_FORWARD_BOARD_ROOT", str(tmp_path / "board"))
    monkeypatch.setattr(db, "get_connection", fake_conn)
    monkeypatch.setattr(F, "picks_with_results", lambda c, **kw: [])
    monkeypatch.setattr(S, "picks_with_results", lambda c, arm, **kw: list(cap3_rows) if arm == "cap3" else [])
    monkeypatch.setattr(SF, "picks_with_results", lambda c: [])
    T.publish_forward_board(tmp_path)
    return {t["key"]: t for t in json.loads((tmp_path / "board" / "tennis.json").read_text())["tests"]}


def test_board_marks_stopped_arms_without_inventing_verdicts(tmp_path, monkeypatch, mem):
    original_stop_note = S.stop_note
    monkeypatch.setattr(S, "stop_note", lambda arm, state=None: original_stop_note(arm, state, as_of="2026-12-29"))
    rows = _board(tmp_path, monkeypatch, mem)
    for key in ("shadow_no_odds_cap", "shadow_no_game_hcp", "shadow_max_disagree20", "featured_gated"):
        assert rows[key]["status"] == "stop" and "已停" in rows[key]["note"] and not rows[key].get("verdict"), key
    assert rows["shadow_cap3"]["status"] == "collecting"           # 未夠 250：照收
    assert rows["shadow_pre_max20"]["status"] != "stop"            # 舊正式版對照保留
    assert rows["earliest_price"]["status"] != "stop"              # 最早價走勢保留


def test_board_marks_cap3_stopped_after_interim_250(tmp_path, monkeypatch, mem):
    import tennis_wc.publish.telegram as T

    sample = [{"prop_id": i, "match_date": "2026-11-07", "result_status": "WON" if i < 125 else "LOST",
               "unit_profit": 1.0 if i < 125 else -1.0} for i in range(250)]
    perf = F.performance(sample)
    assert F.forward_verdict(perf) == "CONTINUE_TO_600"
    state = {"cap3:250": {"settled": 250, "sample": [[r["prop_id"], r["result_status"], r["unit_profit"]] for r in sample],
                          "performance": perf, "verdict": "CONTINUE_TO_600", "message": "m"}}
    (tmp_path / T.FORWARD_STATE).write_text(json.dumps(state))
    row = _board(tmp_path, monkeypatch, mem, cap3_rows=sample)["shadow_cap3"]
    assert row["status"] == "decided" and row["minimum"] == 250 and "終止收集" in row["note"]
    # cap3 record 都唔再收
    assert S._slots_before_stop(mem, S.ARMS["cap3"]) == 0


def test_k253_forward_freezes_exactly_250_and_retries_same_notice(tmp_path, monkeypatch, mem):
    from tennis_wc.publish import telegram as T
    from tennis_wc.select import sharp_forward
    from tennis_wc.store import db as store_db

    monkeypatch.setattr(F, "RULE", F.K253_RULE)
    monkeypatch.setattr(store_db, "get_connection", lambda: nullcontext(mem))
    monkeypatch.setattr(sharp_forward, "picks_with_results", lambda c: [])
    monkeypatch.setenv("WC_FORWARD_BOARD_ROOT", str(tmp_path / "board"))
    F.ensure_schema(mem)
    for pid in range(1, 256):
        day = "2026-12-28" if pid == 1 else F.K253_SINCE
        rule = {2: F.ELO2_RULE, 3: F.K253_ELO1_RULE}.get(pid, F.K253_RULE)
        status = {4: "VOID", 254: None, 255: "PENDING"}.get(pid, "WON" if pid % 2 else "LOST")
        if status is not None:
            mem.execute("INSERT INTO prop_tracker VALUES (?, ?, NULL)", (pid, status))
        mem.execute("""INSERT INTO featured_picks
                     (prop_id, match_id, match_date, rank, run_label, market_key, selection, start_time_utc,
                      odds, featured_at, rule) VALUES (?, ?, ?, ?, '21:00', 'k', 'A', 't', 2, 't', ?)""",
                    (pid, pid, day, pid, rule))
    mem.commit()
    sent = []
    monkeypatch.setattr(T, "notify", lambda message, audience: sent.append((message, audience)) or len(sent) == 2)
    path = tmp_path / T.FORWARD_STATE
    key = f"{F.K253_RULE}:250"

    def board_row():
        T.publish_forward_board(tmp_path)
        rows = json.loads((tmp_path / "board" / "tennis.json").read_text())["tests"]
        return next(r for r in rows if r["key"] == F.K253_RULE)

    assert T.forward_milestone(tmp_path) is None and not path.exists() and not sent
    row = board_row()
    assert (row["count"], row["minimum"], row["status"]) == (249, 250, "collecting")
    mem.execute("INSERT INTO prop_tracker VALUES (254, 'LOST', NULL)")
    mem.execute("UPDATE prop_tracker SET result_status='WON' WHERE id=255")
    mem.commit()
    assert board_row()["status"] == "ready"
    monkeypatch.setattr(F, "RULE", F.K253_ELO1_RULE)   # 舊精選結算時換版，K253 v1 仍要獨立判
    T.forward_milestone(tmp_path)
    frozen = json.loads(path.read_text())[key]
    assert frozen["notification_pending"] is True
    assert [r[0] for r in frozen["sample"]] == list(range(5, 255))
    assert "95% CI" in frozen["message"]
    assert frozen["performance"]["ci_low"] < 0 < frozen["performance"]["ci_high"]
    mem.execute("UPDATE prop_tracker SET result_status='LOST' WHERE id=5")
    mem.commit()
    T.forward_milestone(tmp_path)
    final = json.loads(path.read_text())[key]
    assert final["notification_pending"] is False
    assert final["sample"] == frozen["sample"] and final["performance"] == frozen["performance"]
    assert sent == [(frozen["message"], "primary")] * 2
    assert T.forward_milestone(tmp_path) is None and len(sent) == 2
    row = board_row()
    assert (row["count"], row["minimum"], row["status"], row["roi"]) == (
        250, 250, "decided", frozen["performance"]["roi"])
    final["sample"].pop()
    final["notification_pending"] = True
    path.write_text(json.dumps({key: final}))
    assert T.forward_milestone(tmp_path) is None and len(sent) == 2
    assert json.loads(path.read_text())[key] == final
    assert board_row()["status"] == "error"


# ---------------------------------------------------------------- 第 5 點：UTR／ITF 唔抓唔定價

def test_tier_policy_never_drops_main_events(db):
    from tennis_wc.sources.ingest_odds import tier_policy

    got = {tid: tier_policy(db, tid) for tid, _, _ in TOURNAMENTS}
    assert got == {1: "fetch", 2: "skip", 3: "skip", 4: "fetch", 5: "fetch", 6: "fetch", 7: "fetch",
                   8: "unknown", 9: "skip", 10: "fetch", 11: "fetch", 12: "unknown"}
    assert tier_policy(db, None) == "unknown"
    assert tier_policy(sqlite3.connect(":memory:"), 1) == "unknown"   # 讀唔到級別：照抓、報警


def test_i469_utrecht_is_not_utr_and_selection_is_unchanged(db, monkeypatch):
    from tennis_wc.pricing.props import tier_of
    from tennis_wc.sources.ingest_odds import tier_policy

    # 反例：Utrecht 只係字母撞到，唔再叫 UTR；但亦唔升做巡迴賽（會郁正式揀注）
    assert tier_of("Utrecht", None) == "UNKNOWN"
    assert tier_of("Utrecht Challenger", None) == "UNKNOWN"
    # 正例：獨立 UTR 字、level 寫明 UTR、ITF 先行，全部照舊
    assert tier_of("UTR Pro Series", None) == "UTR"
    assert tier_of("Men's UTR PTT Brisbane", None) == "UTR"
    assert tier_of("Utrecht", "UTR") == "UTR"
    assert tier_of("ITF Utrecht", None) == "ITF"
    # 正式揀注、抓盤口照舊：Utrecht 照唔揀、照抓兼報警
    monkeypatch.setattr(F, "RULE", F.K253_RULE)
    assert 8 not in {c.match_id for c in F.rule_pool(db, [cand(8, 8)], "2026-12-30")}
    assert tier_policy(db, 8) == "unknown"


def test_wta_internal_codes_use_match_day_and_keep_explicit_level(db):
    from tennis_wc.pricing.props import match_tier

    assert match_tier(db, 5, "2026-12-28T10:00:00Z") == ("TOUR", "WTA_125")
    assert match_tier(db, 10) == ("TOUR", "WTA_125")
    assert match_tier(db, 11) == ("TOUR", "WTA_125")
    assert match_tier(db, 12) == ("UNKNOWN", "UNKNOWN")
    assert match_tier(db, 9999) == ("UNKNOWN", None)
    db.execute("UPDATE matches SET match_date='2026-12-28' WHERE id=5")
    assert match_tier(db, 5, "2026-12-30T10:00:00Z") == ("UNKNOWN", "UNKNOWN")
    db.execute("UPDATE matches SET match_date=? WHERE id=5", (F.K253_SINCE,))
    assert match_tier(db, 5) == ("TOUR", "WTA_125")
    db.execute("UPDATE tournament_levels SET level='ITF_W35' WHERE tournament_id=5")
    assert match_tier(db, 5) == ("ITF", "ITF_W35")
    db.execute("UPDATE matches SET tour='ATP' WHERE id=10")
    assert match_tier(db, 10) == ("UNKNOWN", "UNKNOWN")


def test_wta_historical_sealed_loss_is_unchanged_by_classification(db):
    from tennis_wc.pricing.props import match_tier

    # 依已封存 25181／662183 嗰注嘅賽日、狀態同金額，喺測試 DB 重現。
    db.execute("UPDATE matches SET id=25181, match_date='2026-11-30' WHERE id=5")
    db.execute("""INSERT INTO prop_tracker
               (id, prop_key, match_id, match_date, match_label, market_key, line, selection,
                decimal_odds, stake_units, result_status, profit_loss_units, actual_value, recorded_at, updated_at)
               VALUES (662183, 'historical', 25181, '2026-11-30', 'Pridankina vs Ryser', 'player_set_handicap_1.5',
                       1.5, 'Valentina Ryser (+1.5)', 1.72, 1, 'LOST', -1, -2, 't', 't')""")
    F.ensure_schema(db)
    db.execute("""INSERT INTO featured_picks
               (prop_id, match_id, match_date, rank, run_label, market_key, selection, start_time_utc, odds, featured_at)
               VALUES (662183, 25181, '2026-11-30', 1, '21:00', 'player_set_handicap_1.5',
                       'Valentina Ryser (+1.5)', 't', 1.72, 't')""")
    before = tuple(db.execute("SELECT * FROM prop_tracker WHERE id=662183").fetchone())

    for _ in range(2):
        assert match_tier(db, 25181, "2026-12-30T10:00:00Z") == ("UNKNOWN", "UNKNOWN")
        frozen, = F.picks_with_results(db, read_only=True)
        assert (frozen["result_status"], frozen["odds"], frozen["unit_profit"]) == ("LOST", 1.72, -1)

    assert tuple(db.execute("SELECT * FROM prop_tracker WHERE id=662183").fetchone()) == before
    assert tuple(db.execute("SELECT result_status, decimal_odds, stake_units, profit_loss_units "
                            "FROM prop_tracker WHERE id=662183").fetchone()) == ("LOST", 1.72, 1, -1)


def test_prop_pricing_quality_uses_the_same_wta_code_classification(db, monkeypatch):
    from tennis_wc.pricing import props

    now = "2026-12-28T10:00:00Z"
    for mid in (5, 12):
        db.execute("INSERT INTO raw_api_responses (id,provider_name,endpoint,request_url_hash,request_params_json,"
                   "response_json,status_code,fetched_at,created_at) VALUES (?,'test','/x','h','{}','{}',200,?,?)",
                   (mid, now, now))
        for player, odds in (("Ann", 1.8), ("Bea", 2.05)):
            db.execute("INSERT INTO market_odds_snapshots (event_id,match_id,bookmaker,market_key,market_name,"
                       "selection_name,odds,source_provider,raw_response_id,fetched_at,created_at) "
                       "VALUES (?,?, 'Sportsbet','winner_related','Set 1 Winner',?,?,'sportsbet',?,?,?)",
                       (f"e{mid}", mid, player, odds, mid, now, now))
    monkeypatch.setattr(props, "_feature_quality", lambda *a: 0.8)
    monkeypatch.setattr(props, "_match_probabilities_witnessed", lambda *a: ({5: .6, 12: .6}, {}))

    def quality(day):
        return {(r["match_id"], json.loads(r["pricing_evidence_json"])["replay_inputs"]["quality_ok"])
                for r in props.price_date(db, day, now)}

    db.execute("UPDATE matches SET match_date='2026-12-28' WHERE id IN (5,12)")
    assert quality("2026-12-28") == {(5, False), (12, False)}
    db.execute("UPDATE matches SET match_date=? WHERE id IN (5,12)", (F.K253_SINCE,))
    assert quality(F.K253_SINCE) == {(5, True), (12, False)}


def test_event_pages_skip_low_tier_and_alert_on_unknown(monkeypatch):
    from types import SimpleNamespace
    from tennis_wc.sources import ingest_odds

    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.execute("CREATE TABLE raw_api_responses (id INTEGER, provider_name TEXT, endpoint TEXT, response_json TEXT, "
              "entity_type TEXT, entity_external_id TEXT)")
    c.execute("CREATE TABLE odds_snapshots (event_id TEXT, match_id INTEGER, source_provider TEXT, raw_response_id INTEGER)")
    events = [{"event_id": f"e{m}"} for m in (1, 2, 3)]
    c.execute("INSERT INTO raw_api_responses VALUES (10,'sportsbet','/odds',?,'odds','2026-12-30')", (json.dumps(events),))
    c.executemany("INSERT INTO odds_snapshots VALUES (?,?,'sportsbet',10)", [(f"e{m}", m) for m in (1, 2, 3)])
    monkeypatch.setattr(ingest_odds, "get_connection", lambda: c)
    monkeypatch.setattr(ingest_odds, "get_odds_provider", lambda: SimpleNamespace(fetch_event_odds=lambda *a: None))
    monkeypatch.setattr(ingest_odds, "tier_policy", lambda conn, mid: {1: "skip", 2: "unknown", 3: "fetch"}[mid])
    fetched = []

    def fake_ingest(event_ref, match_id, *, receipt_ids):
        fetched.append(match_id)
        receipt_ids.append(match_id)
        return 1
    monkeypatch.setattr(ingest_odds, "ingest_event_odds", fake_ingest)
    out = ingest_odds.enrich_sportsbet_event_markets("2026-12-30")
    assert sorted(fetched) == [2, 3]
    assert (out["listed_events"], out["events"], out["enriched"], out["failed"]) == (3, 2, 2, 0)
    assert (out["skipped_low_tier"], out["unknown_tier"]) == (1, 1)
    assert out["errors"] == [{"error": "unknown_tier_still_fetched", "count": 1, "match_ids": [2], "unbound_events": 0}]


def test_low_tier_is_not_priced_but_still_counted_as_analysed(monkeypatch):
    from tennis_wc import run
    from tennis_wc.model import match_pricing
    from tennis_wc.model.features import feature_builder
    from tennis_wc.sources import ingest_odds
    from tennis_wc.store import predictions

    snaps = [{"match_id": {"value": m}, "match_context": {"start_time_utc": "2099-01-01T00:00:00Z"},
              "feature_set_version": "v", "data_quality": {"is_valid": True}} for m in (1, 2, 3)]
    monkeypatch.setattr(feature_builder, "build_sportsbet_feature_snapshots_for_date", lambda day, skipped: snaps)
    monkeypatch.setattr(match_pricing, "price_match_snapshot", lambda s: {})
    stored = []
    monkeypatch.setattr(predictions, "store_prediction", lambda mid, *a, **kw: stored.append(mid))
    monkeypatch.setattr(ingest_odds, "tier_policy", lambda conn, mid: {1: "skip", 2: "unknown", 3: "fetch"}[mid])
    monkeypatch.setattr(run, "get_connection", lambda: nullcontext(None))
    out = run.predict_matches("2026-12-30", run.Stages())
    assert stored == [2, 3]
    assert out["matches_analysed"] == 3 and out["predictions"] == 2
    assert {"match_id": 1, "reason": "low_tier_not_priced"} in out["pregame_skipped"]


@pytest.mark.parametrize("event_result,flagged", [
    ({"events": 0, "skipped_low_tier": 4, "errors": []}, False),   # 全日 UTR／ITF：唔係抓失敗
    ({"events": 2, "skipped_low_tier": 1, "errors": []}, True),    # 有主要賽事都只得獨贏盤：照報
    ({"events": 0, "errors": []}, True),                           # 冇逐場頁亦唔係因為級別：照報
])
def test_only_match_winner_check_ignores_all_low_tier_days(monkeypatch, event_result, flagged):
    from tennis_wc import run
    from tennis_wc.model import elo_builder
    from tennis_wc.sources import (confirmed_metadata, ingest_matches, ingest_odds, ingest_rankings,
                                   ingest_sackmann, ingest_tournaments)

    for module, name in ((confirmed_metadata, "backfill_confirmed_metadata_for_date"),
                         (ingest_matches, "ingest_default_history"), (ingest_matches, "ingest_upcoming_matches"),
                         (ingest_rankings, "ingest_rankings"), (ingest_sackmann, "ingest_tml_low_tier_history"),
                         (ingest_tournaments, "ingest_tournaments"), (ingest_odds, "ingest_odds")):
        monkeypatch.setattr(module, name, lambda *a, **kw: None)
    monkeypatch.setattr(elo_builder, "build_sackmann_elo", lambda: None)
    monkeypatch.setattr(ingest_rankings, "rankings_cache_fallback", lambda *a, **kw: None)
    monkeypatch.setattr(ingest_odds, "enrich_sportsbet_event_markets", lambda day: event_result)
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE matches (id INTEGER, match_date TEXT)")
    c.execute("CREATE TABLE market_odds_snapshots (match_id INTEGER, market_key TEXT, source_provider TEXT)")
    c.execute("INSERT INTO matches VALUES (1, '2026-12-30')")
    c.execute("INSERT INTO market_odds_snapshots VALUES (1, 'match_winner', 'sportsbet')")
    monkeypatch.setattr(run, "get_connection", lambda: nullcontext(c))
    stages = run.Stages()
    run.refresh_sources("2026-12-30", stages)
    hit = any(e.get("error") == "only_match_winner_odds_captured__multi_market_enrichment_incomplete" for e in stages.errors)
    assert hit is flagged


def test_unstopped_copy_still_behaves_like_before(mem):
    """停收只係 stopped_since；規則本身冇改（同一 arm 未停版本照揀）。"""
    arm = dataclasses.replace(S.ARMS["max_disagree20"], stopped_since=None)
    assert S.arm_candidates(arm, [cand(1, 1, edge=0.2001), cand(2, 1, edge=0.05)]) == [cand(2, 1, edge=0.05)]


def test_cap3_full_day_keeps_empty_later_runs(mem):
    _cap3_rows(mem, 249)
    S.record(mem, '2026-12-30', '21:00', NOW, candidates=[cand(1, 1)], run_id='a')
    S.record(mem, '2026-12-30', '23:00', NOW, candidates=[cand(2, 2)], run_id='b')
    S.record(mem, '2026-12-30', '09:00', NOW, candidates=[], run_id='c')
    assert {r[0] for r in mem.execute("SELECT run_id FROM featured_shadow_runs WHERE arm='cap3' AND match_date='2026-12-30'")} == {'a', 'b', 'c'}


def test_cap3_frozen_verdict_prevents_reopening(mem):
    _cap3_rows(mem, 250, disputed=(1001,))
    state = {'cap3:250': {'verdict': 'CONTINUE_TO_600'}}
    assert S.record(mem, '2026-12-30', '21:00', NOW, candidates=[cand(1, 1)], state=state)['cap3'] == []


def test_cap3_broken_state_stops_but_is_not_called_frozen(mem):
    broken = {'cap3:250': {'verdict': 'CONTINUE_TO_600'}}   # 殘缺：共用驗證器判無效
    assert not F.frozen_core().check(broken['cap3:250'], F.shadow_spec(250)).valid
    note = S.stop_note(S.ARMS['cap3'], broken, as_of='2026-12-30')
    assert note == "判決紀錄唔齊，待核對，暫停收新注" and "凍結" not in note
    # 停收行為唔變
    _cap3_rows(mem, 10)
    assert S.record(mem, '2026-12-30', '21:00', NOW, candidates=[cand(1, 1)], state=broken)['cap3'] == []
    # 有效凍結判決照舊寫「判決凍結後唔再收」
    sample = [[i, 'WON' if i < 125 else 'LOST', 1.0 if i < 125 else -1.0] for i in range(250)]
    perf = F.performance([{'result_status': x[1], 'unit_profit': x[2]} for x in sample])
    valid = {'cap3:250': {'settled': 250, 'sample': sample, 'performance': perf,
                          'verdict': 'CONTINUE_TO_600', 'message': 'm'}}
    assert "判決凍結後唔再收新注" in S.stop_note(S.ARMS['cap3'], valid, as_of='2026-12-30')


def test_k253_before_boundary_preserves_old_tier_and_rule(db, monkeypatch):
    monkeypatch.setattr(F, 'RULE', F.K253_RULE)
    pool = [cand(10, 2), cand(11, 1)]
    assert [c.prop_id for c in F.rule_pool(db, pool, '2026-12-28')] == [10, 11]
    assert F.record(db, '2026-12-28', '21:00', NOW, pool=pool)[0]['rule'] == F.ELO2_RULE
    assert [c.prop_id for c in F.rule_pool(db, pool, '2026-12-29')] == [11]


def test_stop_note_before_effective_date():
    assert S.stop_note(S.ARMS['no_game_hcp'], {}, as_of='2026-12-28') is None
    assert '2026-12-29' in S.stop_note(S.ARMS['no_game_hcp'], {}, as_of='2026-12-29')


def test_inventory_qualifying_does_not_include_quarterfinal(monkeypatch):
    import sys
    from pathlib import Path
    path = Path(__file__).resolve().parents[2] / 'docs/experiments/patches/tennis_k253_rule_20261228'
    monkeypatch.syspath_prepend(str(path))
    import inventory
    assert inventory._qualifying('Q1')
    assert inventory._qualifying('Qualifying')
    assert not inventory._qualifying('Quarterfinal')
    assert not inventory._qualifying(None)


@pytest.mark.parametrize("code_has_result,expected", [(True, 1), (False, 0)])
def test_inventory_history_duplicate_needs_code_match_result(db, monkeypatch, code_has_result, expected):
    from collections import Counter
    from pathlib import Path
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / 'docs/experiments/patches/tennis_k253_rule_20261228'))
    import inventory
    per_t = {5: {"name": "801-2026", "tiers": Counter(), "months": Counter()}}
    match_info = {5: {"tournament_id": 5, "player_a_id": 1, "player_b_id": 2, "match_date": "2026-12-30"}}
    # 編號場冇盤口冇預測、正名孿生場有盤口；只有編號場自己有賽果先算歷史重複行
    out, = inventory._internal_codes(db, per_t, match_info, {1}, {5} if code_has_result else set(),
                                     set(), set(), set(), 0.8)
    assert out["history_duplicate_rows"] == expected
    assert out["with_results"] == int(code_has_result) and out["with_odds"] == 0


def test_request_inventory_distinguishes_preclose(monkeypatch):
    from pathlib import Path
    path = Path(__file__).resolve().parents[2] / 'docs/experiments/patches/tennis_k253_rule_20261228'
    monkeypatch.syspath_prepend(str(path))
    import request_load
    c = sqlite3.connect(':memory:')
    c.row_factory = sqlite3.Row
    c.execute('CREATE TABLE raw_api_responses (id INTEGER, provider_name TEXT, endpoint TEXT, fetched_at TEXT)')
    c.executemany('INSERT INTO raw_api_responses VALUES (?, ?, ?, ?)', [(1,'sportsbet','/mock/odds','2026-12-15T00:00:00Z'), (2,'sportsbet','/event-odds-preclose','2026-12-15T00:00:00Z')])
    result = request_load.build(c, '2026-12-15', '2026-12-15', 30)
    assert result['days'][0]['listing_requests'] == 1
    assert result['days'][0]['preclose_receipts'] == 1


def test_low_tier_prediction_before_k253_uses_old_policy(monkeypatch):
    from tennis_wc import run
    from tennis_wc.model import match_pricing
    from tennis_wc.model.features import feature_builder
    from tennis_wc.sources import ingest_odds
    from tennis_wc.store import predictions
    snapshot = {'match_id': {'value': 1}, 'match_context': {'start_time_utc': '2099-01-01T00:00:00Z'}, 'feature_set_version': 'v', 'data_quality': {'is_valid': True}}
    monkeypatch.setattr(feature_builder, 'build_sportsbet_feature_snapshots_for_date', lambda day, skipped: [snapshot])
    monkeypatch.setattr(match_pricing, 'price_match_snapshot', lambda s: {})
    stored = []
    monkeypatch.setattr(predictions, 'store_prediction', lambda mid, *a, **kw: stored.append(mid))
    monkeypatch.setattr(ingest_odds, 'tier_policy', lambda conn, mid: 'skip')
    monkeypatch.setattr(run, 'get_connection', lambda: nullcontext(None))
    run.predict_matches('2026-12-28', run.Stages())
    assert stored == [1]


def test_props_do_not_price_old_low_tier_predictions_after_boundary(db, monkeypatch):
    from types import SimpleNamespace
    from tennis_wc.pricing import props

    # 2 係 ITF，5 係已對應嘅 WTA125，12 仍然未明。三場都有現成預測。
    quotes = [{"match_id": mid, "bookmaker": "b", "source_provider": "s"} for mid in (2, 5, 12)]
    monkeypatch.setattr(props.q, "rows_for_date", lambda *a: quotes)
    monkeypatch.setattr(props, "_match_probabilities_witnessed", lambda *a: ({2: .6, 5: .6, 12: .6}, {2: 20, 5: 50, 12: 120}))
    monkeypatch.setattr(props, "_Match", lambda conn, meta, rows, now: SimpleNamespace(meta=meta, evidence={}))
    monkeypatch.setattr(props, "_price_match",
                        lambda conn, m, rows, day, p_a, weight: [(m.meta["id"], p_a, m.evidence["match_prediction_id"])])
    assert props.price_date_witnessed(db, "2026-12-28", "now") == ([(2, .6, 20), (5, .6, 50), (12, .6, 120)], {2: 20, 5: 50, 12: 120})
    assert props.price_date_witnessed(db, F.K253_SINCE, "now") == ([(5, .6, 50), (12, .6, 120)], {5: 50, 12: 120})
    quotes[:] = quotes[:1]
    monkeypatch.setattr(props, "_match_probabilities_witnessed", lambda *a: pytest.fail("全日停定價，毋須讀舊預測"))
    assert props.price_date_witnessed(db, F.K253_SINCE, "now") == ([], {})


def test_forward_state_corrupt_is_not_unjudged(tmp_path):
    import tennis_wc.publish.telegram as T
    assert T.load_forward_state(tmp_path, strict=True) == {}
    (tmp_path / T.FORWARD_STATE).write_text('{broken')
    with pytest.raises(ValueError):
        T.load_forward_state(tmp_path, strict=True)
    with pytest.raises(ValueError):
        T.forward_milestone(tmp_path)
    assert (tmp_path / T.FORWARD_STATE).read_text() == '{broken'


def test_cap3_full_unfrozen_records_first_pass(mem):
    _cap3_rows(mem, 249, pending=1)
    S.record(mem, '2026-12-30', '21:00', NOW, candidates=[], state={})
    assert mem.execute("SELECT COUNT(*) FROM featured_shadow_runs WHERE arm='cap3' AND match_date='2026-12-30'").fetchone()[0] == 1


def test_cap3_limit_does_not_apply_before_k253(mem):
    _cap3_rows(mem, 249)
    result = S.record(mem, '2026-12-28', '21:00', NOW, candidates=[cand(1, 1), cand(2, 2)], state={})
    assert len(result['cap3']) == 2


def test_historical_card_uses_historical_rule(monkeypatch):
    monkeypatch.setattr(F, 'RULE', F.K253_RULE)
    text = F.telegram_message('2026-12-28', [], kind='main', perf=F.performance([]))
    assert 'K253 新規則' not in text


def test_replay_k253_applies_on_historical_date(db, monkeypatch):
    from pathlib import Path
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / 'docs/experiments/patches/tennis_k253_rule_20261228'))
    import replay
    monkeypatch.setattr(F, 'candidates', lambda *a, **kw: [cand(1, 1, odds=3.8)])
    result = replay._replay_day(db, '2026-12-02', [('21:00', '2026-12-01T10:00:00Z', 'r')], {}, F.K253_RULE, set(), set(), {})
    assert result == []


def test_cap3_frozen_250_is_final_even_when_ci_crosses_zero():
    sample = [[i, 'WON' if i < 125 else 'LOST', 1.0 if i < 125 else -1.0] for i in range(250)]
    perf = F.performance([{'result_status': x[1], 'unit_profit': x[2]} for x in sample])
    frozen = {'settled': 250, 'sample': sample, 'performance': perf, 'verdict': 'CONTINUE_TO_600', 'message': 'old'}
    assert F.frozen_core().check(frozen, F.shadow_spec(250)).valid
    assert F.frozen_is_final('cap3', frozen)


def test_state_read_failure_only_blocks_cap3(mem, monkeypatch):
    import tennis_wc.publish.telegram as T
    def fail(*args, **kwargs):
        raise PermissionError('unreadable')
    monkeypatch.setattr(T, 'load_forward_state', fail)
    added = S.record(mem, '2026-12-30', '21:00', NOW, candidates=[cand(1, 1)])
    assert added['cap3'] == []
    assert len(added['pre_max20']) == 1


def test_cap3_board_uses_250_before_freeze(tmp_path, monkeypatch, mem):
    sample = [{'prop_id': i, 'match_date': '2026-11-07', 'result_status': 'WON', 'unit_profit': 1.0} for i in range(250)]
    row = _board(tmp_path, monkeypatch, mem, cap3_rows=sample)['shadow_cap3']
    assert row['minimum'] == 250
    assert row['status'] == 'ready'


def test_request_load_uses_listing_card_date(monkeypatch):
    import importlib.util
    from pathlib import Path
    folder = Path(__file__).resolve().parents[2] / 'docs/experiments/patches/tennis_k253_rule_20261228'
    monkeypatch.syspath_prepend(str(folder))
    spec = importlib.util.spec_from_file_location('request_load_k253', folder / 'request_load.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    c = sqlite3.connect(':memory:')
    c.row_factory = sqlite3.Row
    c.execute('CREATE TABLE raw_api_responses (id INTEGER, provider_name TEXT, endpoint TEXT, fetched_at TEXT, entity_external_id TEXT)')
    c.execute("INSERT INTO raw_api_responses VALUES (1,'sportsbet','/mock/odds','2026-12-27T12:00:00Z','2026-12-28')")
    result = mod.build(c, '2026-12-28', '2026-12-28', 30)
    assert result['days'][0]['listing_requests'] == 1
