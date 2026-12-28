import json
import sqlite3
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from services.tennis_tracking import export_tennis_tracking


def database(path):
    c = sqlite3.connect(path)
    c.executescript("""
    CREATE TABLE players(id INTEGER PRIMARY KEY,name TEXT);
    INSERT INTO players VALUES(1,'Player A'),(2,'Player B');
    CREATE TABLE matches(id INTEGER PRIMARY KEY,match_date TEXT,player_a_id INTEGER,player_b_id INTEGER,start_time_utc TEXT,fixture_status TEXT,tour TEXT);
    INSERT INTO matches VALUES(1,'2026-10-26',1,2,'2026-10-26T22:00:00Z','ACTIVE','ATP');
    CREATE TABLE match_results(id INTEGER PRIMARY KEY,match_id INTEGER,winner_player_id INTEGER,source_provider TEXT,score_json TEXT,created_at TEXT);
    CREATE TABLE prop_tracker(id INTEGER PRIMARY KEY,match_id INTEGER,match_date TEXT,is_value INTEGER,market_key TEXT,selection TEXT,decimal_odds REAL,stake_units REAL,result_status TEXT,profit_loss_units REAL,recorded_at TEXT,is_point_in_time INTEGER);
    CREATE TABLE clv_tracker(id INTEGER PRIMARY KEY,recommendation_type TEXT,source_id INTEGER,match_id INTEGER,match_date TEXT,selection_name TEXT,odds_taken REAL,result_status TEXT,recorded_at TEXT);
    CREATE TABLE combo_tracker(id INTEGER PRIMARY KEY,combo_key TEXT,match_id INTEGER,match_date TEXT,match_label TEXT,legs_json TEXT,combo_odds REAL,result_status TEXT,recorded_at TEXT);
    CREATE TABLE predictions(id INTEGER PRIMARY KEY,match_id INTEGER,match_date TEXT,selection_name TEXT,current_market_odds REAL,decision TEXT,created_at TEXT);
    CREATE TABLE market_predictions(id INTEGER PRIMARY KEY,match_id INTEGER,selection_name TEXT,odds REAL,decision TEXT,created_at TEXT);
    CREATE TABLE prop_live_bets(id INTEGER PRIMARY KEY,prop_id INTEGER,odds_taken REAL,stake_aud REAL,placed_at TEXT,currency TEXT);
    """)
    return c


def prop(c, i=1, recorded="2026-10-26T20:00:00Z", pit=1):
    c.execute(
        "INSERT INTO prop_tracker VALUES(?,1,?,1,?,?,?,?,?,?,?,?)",
        (i, "2026-10-26", "aces", "Player A Over 3.5", 2.0, 0.5, "WON", 0.5, recorded, pit),
    )


def test_exports_every_value_single_without_top_two_cap(tmp_path):
    path = tmp_path / "db"
    c = database(path)
    for i in range(1, 8):
        prop(c, i)
    c.commit()
    c.close()
    out = export_tennis_tracking(path)
    assert out["status"] == "valid"
    assert len(out["records"]) == 7
    assert len({r["id"] for r in out["records"]}) == 7
    assert out["source_counts"]["prop_tracker"] == 7
    assert {r["day"] for r in out["records"]} == {"2026-10-27"}  # Sydney, not source UTC date


def test_old_match_market_and_combo_paper_rows_are_not_shown(tmp_path):
    path = tmp_path / "db"
    c = database(path)
    prop(c, 1)
    c.execute("INSERT INTO combo_tracker VALUES(1,'k',1,'2026-10-26','A + B','[]',3.0,'PENDING','2026-10-26T20:00:00Z')")
    c.execute("INSERT INTO predictions VALUES(1,1,'2026-10-26','Player A',1.8,'BET','2026-10-26T20:00:00Z')")
    c.execute("INSERT INTO market_predictions VALUES(1,1,'Player A',1.8,'BET','2026-10-26T20:00:00Z')")
    c.commit()
    c.close()
    assert [r["kind"] for r in export_tennis_tracking(path)["records"]] == ["prop"]


def test_late_disputed_unknown_and_void_stay_visible(tmp_path):
    path = tmp_path / "db"
    c = database(path)
    prop(c, 1, recorded="2026-10-26T23:00:00Z")
    prop(c, 2, pit=None)
    prop(c, 3)
    c.execute("UPDATE prop_tracker SET result_status='VOID',profit_loss_units=0 WHERE id=3")
    c.commit()
    c.close()
    rows = export_tennis_tracking(path)["records"]
    assert len(rows) == 3
    assert rows[0]["point_in_time"] is False
    assert rows[1]["point_in_time"] is True  # exact clocks establish timing even without old flag
    assert rows[2]["state"] == "void" and rows[2]["unit_profit"] == 0
    c = sqlite3.connect(path)
    c.execute("UPDATE matches SET fixture_status='DISPUTED'")
    c.commit()
    c.close()
    rows = export_tennis_tracking(path)["records"]
    assert all(r["state"] == "unverified" and not r["point_in_time"] for r in rows)



def test_native_actual_bets_are_separate_and_use_taken_odds(tmp_path):
    path = tmp_path / "db"
    c = database(path)
    prop(c)
    c.execute("INSERT INTO prop_live_bets VALUES(1,1,2.2,25,'2026-10-26T20:00:00Z','AUD')")
    c.commit()
    c.close()
    out = export_tennis_tracking(path)
    assert len(out["actual_bets"]) == 1 and len(out["records"]) == 1
    assert out["actual_bets"][0]["odds"] == 2.2
    assert out["actual_bets"][0]["stake_aud"] == 25
    assert "unit_profit" not in out["actual_bets"][0]




def test_read_only_and_missing_db_does_not_create_file(tmp_path):
    path = tmp_path / "missing.db"
    assert export_tennis_tracking(path)["status"] == "unavailable"
    assert not path.exists()
    c = database(path)
    prop(c)
    c.commit()
    c.close()
    before = path.read_bytes()
    export_tennis_tracking(path)
    assert before == path.read_bytes()


def test_boolean_player_props_export_verified_subject_for_both_fixture_sides(tmp_path):
    path = tmp_path / "db"
    c = database(path)
    for i in range(1, 5):
        prop(c, i)
    c.execute("ALTER TABLE prop_tracker ADD COLUMN subject_player_id INTEGER")
    c.execute("UPDATE prop_tracker SET selection='Yes',market_key='player_win_a_set_1'")
    c.execute("UPDATE prop_tracker SET subject_player_id=2,market_key='player_win_a_set_2' WHERE id=2")
    c.execute("UPDATE prop_tracker SET subject_player_id=999 WHERE id=3")
    c.execute("UPDATE prop_tracker SET market_key='player_win_a_set_999' WHERE id=4")
    c.commit()
    c.close()
    rows = export_tennis_tracking(path)["records"]
    assert [r["subject_player_name"] for r in rows] == ["Player A", "Player B", None, None]
    assert [r["subject_player_id"] for r in rows] == [1, 2, None, None]
    assert all(r["selection"] == "Yes" for r in rows)  # raw saved selection is unchanged





def test_featured_picks_use_frozen_odds_and_stay_separate(tmp_path):
    path = tmp_path / "db"
    c = database(path)
    prop(c, 1)
    c.execute("UPDATE prop_tracker SET decimal_odds=1.5 WHERE id=1")  # later re-price
    c.execute(
        "CREATE TABLE featured_picks(id INTEGER PRIMARY KEY,prop_id INTEGER,match_id INTEGER,"
        "match_date TEXT,rank INTEGER,run_label TEXT,market_key TEXT,selection TEXT,match_label TEXT,"
        "feed_market_name TEXT,feed_selection_name TEXT,start_time_utc TEXT,odds REAL,edge REAL,"
        "ev REAL,model_prob REAL,featured_at TEXT)"
    )
    c.execute(
        "INSERT INTO featured_picks VALUES(1,1,1,'2026-10-27',1,'21:00','first_set_winner_1','Player A',"
        "'Player A vs Player B','Set 1 Winner','Player A','2026-10-26T22:00:00Z',2.4,0.2,0.1,0.5,"
        "'2026-10-26T10:00:00Z')"
    )
    c.executescript("""CREATE TABLE market_captures(id INTEGER, match_id INTEGER, raw_response_id INTEGER, captured_at TEXT, source_provider TEXT, bookmaker TEXT, target_table TEXT, listed INTEGER);
        CREATE TABLE market_odds_snapshots(match_id INTEGER, raw_response_id INTEGER, source_provider TEXT, bookmaker TEXT, market_name TEXT, selection_name TEXT, odds REAL);
        INSERT INTO market_captures VALUES (1,1,10,'2026-10-26T11:00:00Z','sportsbet','sportsbet','market_odds_snapshots',1);
        INSERT INTO market_odds_snapshots VALUES (1,10,'sportsbet','sportsbet','Set 1 Winner','Player A',1.8);""")
    c.commit()
    c.close()
    out = export_tennis_tracking(path)
    assert out["warnings"] == []
    featured = [r for r in out["records"] if r["kind"] == "featured"]
    (pick,) = featured
    assert pick["id"] == "tennis:featured:1"
    assert pick["odds"] == 2.4 and pick["unit_profit"] == 1.4
    assert pick["visible_price"]["odds"] == 1.8
    assert pick["point_in_time"] is True and pick["featured_rank"] == 1
    assert pick["sportsbet_market"] == "Set 1 Winner"
    assert len([r for r in out["records"] if r["kind"] == "prop"]) == 1


def test_featured_pick_keeps_its_card_day_when_the_match_is_rescheduled(tmp_path):
    path = tmp_path / "db"
    c = database(path)
    prop(c, 1)
    c.execute(
        "CREATE TABLE featured_picks(id INTEGER PRIMARY KEY,prop_id INTEGER,match_id INTEGER,"
        "match_date TEXT,rank INTEGER,run_label TEXT,market_key TEXT,selection TEXT,match_label TEXT,"
        "feed_market_name TEXT,feed_selection_name TEXT,start_time_utc TEXT,odds REAL,edge REAL,"
        "ev REAL,model_prob REAL,featured_at TEXT)"
    )
    c.execute(
        "INSERT INTO featured_picks VALUES(1,1,1,'2026-10-27',10,'09:00','first_set_winner_1','Player A',"
        "'Player A vs Player B','Set 1 Winner','Player A','2026-10-27T10:20:00Z',2.1,0.2,0.1,0.5,"
        "'2026-10-26T10:00:00Z')"
    )
    # Rain delay: 21:20 Sydney on the 27th becomes 00:10 on the 28th.
    c.execute("UPDATE matches SET start_time_utc='2026-10-27T13:10:00Z', match_date='2026-10-28' WHERE id=1")
    c.commit()
    c.close()
    (pick,) = [r for r in export_tennis_tracking(path)["records"] if r["kind"] == "featured"]
    assert pick["day"] == "2026-10-27"
    assert pick["start_time_utc"].startswith("2026-10-27T13:10")  # the real start is still shown


def test_missing_featured_table_adds_no_warning(tmp_path):
    path = tmp_path / "db"
    c = database(path)
    prop(c, 1)
    c.commit()
    c.close()
    out = export_tennis_tracking(path)
    assert out["warnings"] == []
    assert not [r for r in out["records"] if r["kind"] == "featured"]


def test_prop_cards_carry_sportsbets_english_market_and_selection(tmp_path):
    path = tmp_path / "db"
    c = database(path)
    prop(c, 1)
    prop(c, 2)
    c.execute("ALTER TABLE prop_tracker ADD COLUMN feed_market_name TEXT")
    c.execute("ALTER TABLE prop_tracker ADD COLUMN feed_selection_name TEXT")
    c.execute("UPDATE prop_tracker SET feed_market_name='Set 1 Winner', feed_selection_name='Player A' WHERE id=1")
    c.commit()
    c.close()
    one, two = export_tennis_tracking(path)["records"]
    assert one["sportsbet_market"] == "Set 1 Winner" and one["selection"] == "Player A"
    assert two["sportsbet_market"] is None and two["selection"] == "Player A Over 3.5"


def test_open_bets_carry_the_latest_sportsbet_event_id(tmp_path):
    path = tmp_path / "db"
    c = database(path)
    prop(c, 1)
    prop(c, 2)
    c.execute("UPDATE prop_tracker SET result_status='PENDING' WHERE id=1")
    c.execute("CREATE TABLE odds_snapshots(id INTEGER PRIMARY KEY,event_id TEXT,match_id INTEGER,source_provider TEXT)")
    c.executemany("INSERT INTO odds_snapshots VALUES(?,?,?,?)",
                  [(1, "111", 1, "sportsbet"), (2, "222", 1, "sportsbet"), (3, "x-9", 1, "other")])
    c.commit()
    c.close()
    by_id = {r["id"]: r for r in export_tennis_tracking(path)["records"]}
    assert by_id["tennis:prop:1"]["sportsbet_event_id"] == "222"  # open bet: newest Sportsbet id
    assert by_id["tennis:prop:2"]["sportsbet_event_id"] is None    # settled: no link, no lookup


def test_missing_odds_table_leaves_no_event_id(tmp_path):
    path = tmp_path / "db"
    c = database(path)
    prop(c, 1)
    c.execute("UPDATE prop_tracker SET result_status='PENDING'")
    c.commit()
    c.close()
    out = export_tennis_tracking(path)
    assert out["status"] == "valid" and out["records"][0]["sportsbet_event_id"] is None


def test_shadow_arms_sit_beside_the_real_featured_over_the_same_dates(tmp_path):
    path = tmp_path / "db"
    c = database(path)
    prop(c, 1)
    prop(c, 2)
    c.execute("UPDATE prop_tracker SET result_status='LOST' WHERE id=2")
    c.execute(
        "CREATE TABLE featured_picks(id INTEGER PRIMARY KEY,prop_id INTEGER,match_id INTEGER,"
        "match_date TEXT,rank INTEGER,run_label TEXT,market_key TEXT,selection TEXT,match_label TEXT,"
        "feed_market_name TEXT,feed_selection_name TEXT,start_time_utc TEXT,odds REAL,edge REAL,"
        "ev REAL,model_prob REAL,featured_at TEXT)")
    c.execute("INSERT INTO featured_picks VALUES(1,2,1,'2026-10-27',1,'21:00','player_game_handicap_1.5','A',"
              "'A v B','m','A','2026-10-26T22:00:00Z',2.0,0.2,0.1,0.5,'2026-10-26T10:00:00Z')")
    c.execute(
        "CREATE TABLE featured_shadow_picks(id INTEGER PRIMARY KEY,arm TEXT,prop_id INTEGER,match_id INTEGER,"
        "match_date TEXT,rank INTEGER,run_label TEXT,market_key TEXT,selection TEXT,match_label TEXT,"
        "start_time_utc TEXT,odds REAL,edge REAL,ev REAL,model_prob REAL,featured_at TEXT)")
    c.execute("INSERT INTO featured_shadow_picks VALUES(1,'no_game_hcp',1,1,'2026-10-27',1,'21:00',"
              "'first_set_winner_1','A','A v B','2026-10-26T22:00:00Z',2.5,0.1,0.1,0.5,'2026-10-26T10:00:00Z')")
    c.commit()
    c.close()
    arms = {a["name"]: a for a in export_tennis_tracking(path)["shadow_arms"]}
    assert set(arms) >= {"cap3", "no_game_hcp"}
    arm = arms["no_game_hcp"]
    assert arm["label"] == "唔揀全場讓局" and arm["experiment"] == "EXP-20261120-51"
    assert arm["shadow"]["settled"] == 1 and arm["shadow"]["roi"] == 1.5
    assert arm["real_same_dates"]["settled"] == 1 and arm["real_same_dates"]["roi"] == -1.0
    assert arms["cap3"]["shadow"]["settled"] == 0 and arms["cap3"]["since"] is None


def _disputed_shadow_db(path, *, results_table=True):
    c = database(path)
    c.execute("INSERT INTO matches VALUES(2,'2026-10-26',1,2,'2026-10-26T23:00:00Z','ACTIVE','ATP')")
    c.execute("INSERT INTO match_results(match_id,winner_player_id,source_provider) VALUES(2,1,'a'),(2,2,'b')")
    if not results_table:
        c.execute("DROP TABLE match_results")
    for pid, match_id, status in ((1, 1, "WON"), (2, 2, "WON"), (11, 1, "LOST"), (12, 2, "WON")):
        c.execute("INSERT INTO prop_tracker VALUES(?,?,'2026-10-26',1,'aces','s',2.0,1,?,0,'2026-10-26T20:00:00Z',1)",
                  (pid, match_id, status))
    c.execute(
        "CREATE TABLE featured_picks(id INTEGER PRIMARY KEY,prop_id INTEGER,match_id INTEGER,"
        "match_date TEXT,rank INTEGER,run_label TEXT,market_key TEXT,selection TEXT,match_label TEXT,"
        "feed_market_name TEXT,feed_selection_name TEXT,start_time_utc TEXT,odds REAL,edge REAL,"
        "ev REAL,model_prob REAL,featured_at TEXT)")
    c.execute(
        "CREATE TABLE featured_shadow_picks(id INTEGER PRIMARY KEY,arm TEXT,prop_id INTEGER,match_id INTEGER,"
        "match_date TEXT,rank INTEGER,run_label TEXT,market_key TEXT,selection TEXT,match_label TEXT,"
        "start_time_utc TEXT,odds REAL,edge REAL,ev REAL,model_prob REAL,featured_at TEXT)")
    for pid, match_id in ((11, 1), (12, 2)):
        c.execute("INSERT INTO featured_picks VALUES(?,?,?,'2026-10-27',1,'21:00','first_set_winner_1','A','A v B','m','A',"
                  "'2026-10-26T22:00:00Z',2.0,0.1,0.1,0.5,'2026-10-26T10:00:00Z')",
                  (pid, pid, match_id))
    for pid, match_id in ((1, 1), (2, 2)):
        c.execute("INSERT INTO featured_shadow_picks VALUES(?,'cap3',?,?,'2026-10-27',1,'21:00','first_set_winner_1','A','A v B',"
                  "'2026-10-26T22:00:00Z',2.0,0.1,0.1,0.5,'2026-10-26T10:00:00Z')",
                  (pid, pid, match_id))
    c.commit()
    c.close()


def test_shadow_progress_excludes_disputed_results_on_both_sides(tmp_path):
    path = tmp_path / "db"
    _disputed_shadow_db(path)
    arm = {a["name"]: a for a in export_tennis_tracking(path)["shadow_arms"]}["cap3"]
    assert arm["shadow"]["settled"] == 1 and arm["shadow"]["roi"] == 1.0          # match 2 爭議，剔走
    assert arm["real_same_dates"]["settled"] == 1 and arm["real_same_dates"]["roi"] == -1.0
    assert arm["since"] == "2026-10-27" and "error" not in arm


def test_shadow_progress_errors_without_match_results(tmp_path):
    path = tmp_path / "db"
    _disputed_shadow_db(path, results_table=False)
    arm = {a["name"]: a for a in export_tennis_tracking(path)["shadow_arms"]}["cap3"]
    assert arm["error"].startswith("dispute_check_unavailable")
    assert arm["shadow"] == {} and arm["real_same_dates"] == {}


def test_shadow_arms_empty_without_the_table(tmp_path):
    path = tmp_path / "db"
    database(path).close()
    assert export_tennis_tracking(path)["shadow_arms"] == []


def _gate_db(path, *, shadow_runs):
    """60 個賽日、每日 10 注 live 全贏；shadow 零注，run log 有／冇。"""
    c = database(path)
    c.execute(
        "CREATE TABLE featured_picks(id INTEGER PRIMARY KEY,prop_id INTEGER,match_id INTEGER,"
        "match_date TEXT,rank INTEGER,run_label TEXT,market_key TEXT,selection TEXT,match_label TEXT,"
        "feed_market_name TEXT,feed_selection_name TEXT,start_time_utc TEXT,odds REAL,edge REAL,"
        "ev REAL,model_prob REAL,featured_at TEXT,run_id TEXT)")
    c.execute(
        "CREATE TABLE featured_shadow_picks(id INTEGER PRIMARY KEY,arm TEXT,prop_id INTEGER,match_id INTEGER,"
        "match_date TEXT,rank INTEGER,run_label TEXT,market_key TEXT,selection TEXT,match_label TEXT,"
        "start_time_utc TEXT,odds REAL,edge REAL,ev REAL,model_prob REAL,featured_at TEXT)")
    c.execute("CREATE TABLE featured_run_log(match_date TEXT,run_label TEXT,run_id TEXT,ran_at TEXT,PRIMARY KEY(match_date,run_label,run_id))")
    c.execute("CREATE TABLE featured_shadow_runs(arm TEXT,match_date TEXT,run_label TEXT,run_id TEXT,ran_at TEXT,"
              "PRIMARY KEY(arm,match_date,run_label,run_id))")
    days = [f"2026-12-{d:02d}" for d in range(2, 31)] + [f"2027-01-{d:02d}" for d in range(1, 32)]
    pid = 100
    for day in days:
        c.execute("INSERT INTO featured_run_log VALUES(?,?,'r1',?)", (day, "21:00", day + "T00:00:00Z"))
        if shadow_runs:
            c.execute("INSERT INTO featured_shadow_runs VALUES('no_data_gate',?,?,'r1',?)", (day, "21:00", day + "T00:00:00Z"))
        for _ in range(10):
            pid += 1
            c.execute("INSERT INTO prop_tracker VALUES(?,1,?,1,'k','s',2.0,1,'WON',1,'t',1)", (pid, day))
            c.execute("INSERT INTO featured_picks VALUES(?,?,1,?,1,'21:00','k','s','l','m','s','t',2.0,0.1,0.1,0.5,'t','r1')",
                      (pid, pid, day))
    c.commit()
    c.close()


def test_gate_arm_progress_uses_live_denominator_and_same_verified_pairs(tmp_path, monkeypatch):
    from tennis_wc.select import featured
    from tennis_wc.select import featured_shadow
    monkeypatch.setattr(featured, "ODDS_CAP_SINCE", "2100-01-01")
    path = tmp_path / "paired"
    _gate_db(path, shadow_runs=True)
    arm = {a["name"]: a for a in export_tennis_tracking(path)["shadow_arms"]}["no_data_gate"]
    assert arm["progress"]["settled"] == 600 and arm["target"] == 600 and arm["progress"]["paired_days"] == 60
    assert arm["verdict"] == "GATE_HELPS"                                   # shadow 有跑完零注 → 600 live 可判


def test_gate_arm_not_judged_when_shadow_has_no_run_records(tmp_path):
    path = tmp_path / "unpaired"
    _gate_db(path, shadow_runs=False)
    arm = {a["name"]: a for a in export_tennis_tracking(path)["shadow_arms"]}["no_data_gate"]
    assert arm["verdict"] is None and arm["progress"]["settled"] == 0 and arm["progress"]["paired_days"] == 0


def test_gate_arm_shows_frozen_600_verdict_not_recompute(tmp_path, monkeypatch):
    path = tmp_path / "frozen"
    _gate_db(path, shadow_runs=True)
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "featured-forward-state.json").write_text('{"no_data_gate:600": {"verdict": "GATE_HURTS"}}')
    monkeypatch.setenv("TENNIS_LOG_DIR", str(logs))
    arm = {a["name"]: a for a in export_tennis_tracking(path)["shadow_arms"]}["no_data_gate"]
    assert arm["verdict"] == "GATE_HURTS"                                   # 即時重算係 GATE_HELPS，但已凍結判決優先


def test_snapshot_uses_runtime_state_next_to_db(tmp_path, monkeypatch):
    from services.multisport_exporter import export_tennis_snapshot

    runtime = tmp_path / "runtime"
    runtime.mkdir()
    path = runtime / "tennis_wc.db"
    _gate_db(path, shadow_runs=True)
    logs = runtime / "data" / "logs"
    logs.mkdir(parents=True)
    (logs / "featured-forward-state.json").write_text('{"no_data_gate:600": {"verdict": "GATE_HURTS"}}')
    monkeypatch.delenv("TENNIS_LOG_DIR", raising=False)
    snapshot = export_tennis_snapshot(path)
    arm = {a["name"]: a for a in snapshot["tracking"]["shadow_arms"]}["no_data_gate"]
    assert arm["verdict"] == "GATE_HURTS"


def test_featured_uses_archived_probability_when_prop_is_repriced(tmp_path):
    path = tmp_path / 'db'
    c = database(path)
    prop(c, 1)
    c.execute('ALTER TABLE prop_tracker ADD COLUMN blended_prob REAL')
    c.execute('UPDATE prop_tracker SET blended_prob=0.7541 WHERE id=1')
    c.execute('CREATE TABLE featured_picks (id INTEGER, prop_id INTEGER, match_id INTEGER, match_date TEXT, rank INTEGER, market_key TEXT, selection TEXT, odds REAL, edge REAL, ev REAL, model_prob REAL, featured_at TEXT)')
    c.execute("INSERT INTO featured_picks VALUES (1,1,1,'2026-10-27',1,'first_set_winner_1','Player A',2.0,0.1,0.1,0.716,'2026-10-26T10:00:00Z')")
    c.commit()
    c.close()
    pick = next(r for r in export_tennis_tracking(path)['records'] if r['kind'] == 'featured')
    assert pick['model_probability'] == 0.716
    assert all('75%' not in reason for reason in pick['reasons'])
    assert pick['subject_player_id'] is None


def test_prediction_at_same_second_uses_larger_id():
    from services.tennis_tracking import _match_predictions, _prediction_at

    rows = [
        {"id": 9, "created_at": "2026-12-02T01:00:00Z"},
        {"id": 3, "created_at": "2026-12-02T01:00:00Z"},
        {"id": 10, "created_at": "2026-12-02T01:00:01Z"},
    ]
    assert _prediction_at(rows, "2026-12-02T01:00:00Z")["id"] == 9
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE predictions (id INTEGER, match_id INTEGER, selection_player_id INTEGER, model_probability REAL, no_vig_market_probability REAL, created_at TEXT)")
    conn.executemany("INSERT INTO predictions VALUES (?, 1, 1, 0.5, 0.5, ?)",
                     [(row["id"], row["created_at"]) for row in rows])
    assert _prediction_at(_match_predictions(conn, [1])[1], "2026-12-02T01:00:00Z")["id"] == 9
    conn.close()


def test_legacy_featured_pick_exports_subject_identity_from_prop(tmp_path):
    path = tmp_path / "db"
    c = database(path)
    prop(c, 1)
    c.execute("ALTER TABLE prop_tracker ADD COLUMN subject_player_id INTEGER")
    c.execute("UPDATE prop_tracker SET subject_player_id=2 WHERE id=1")
    c.execute(
        "CREATE TABLE featured_picks(id INTEGER PRIMARY KEY,prop_id INTEGER,match_id INTEGER,"
        "match_date TEXT,rank INTEGER,run_label TEXT,market_key TEXT,selection TEXT,match_label TEXT,"
        "feed_market_name TEXT,feed_selection_name TEXT,start_time_utc TEXT,odds REAL,edge REAL,"
        "ev REAL,model_prob REAL,featured_at TEXT)"
    )
    c.execute(
        "INSERT INTO featured_picks VALUES(1,1,1,'2026-10-27',1,'21:00','first_set_winner_1','Player B',"
        "'Player A vs Player B','Set 1 Winner','Player B',NULL,2.4,0.2,0.1,0.5,'2026-10-26T10:00:00Z')"
    )
    c.commit()
    c.close()
    (pick,) = [r for r in export_tennis_tracking(path)["records"] if r["kind"] == "featured"]
    assert pick["subject_player_id"] == 2 and pick["subject_player_name"] == "Player B"


def test_prop_exports_three_distinct_probabilities(tmp_path):
    path = tmp_path / "db"
    c = database(path)
    prop(c)
    for col in ("model_prob_raw", "market_prob_fair", "blended_prob"):
        c.execute(f"ALTER TABLE prop_tracker ADD COLUMN {col} REAL")
    c.execute("UPDATE prop_tracker SET model_prob_raw=.6162, market_prob_fair=.4634, blended_prob=.47")
    c.commit()
    c.close()
    row = export_tennis_tracking(path)["records"][0]
    assert (row["model_probability"], row["no_vig_market_probability"], row["pricing_probability"]) == (.6162, .4634, .47)


def test_shadow_dashboard_uses_frozen_performance(tmp_path, monkeypatch):
    from services.tennis_tracking import _shadow_arms
    from tennis_wc.select import featured as F, featured_shadow as S
    from tennis_wc.publish import telegram as T
    c = sqlite3.connect(':memory:')
    c.row_factory = sqlite3.Row
    c.executescript('CREATE TABLE featured_shadow_picks(id INTEGER); CREATE TABLE featured_picks(match_date TEXT, odds REAL, prop_id INTEGER); CREATE TABLE prop_tracker(id INTEGER, result_status TEXT);')
    monkeypatch.setattr(S, 'ARMS', {'no_game_hcp': S.ARMS['no_game_hcp']})
    monkeypatch.setattr(S, 'real_arm_same_dates', lambda *args: F.performance([]))
    latest = [{'prop_id': i, 'match_date': '2026-12-01', 'result_status': 'LOST', 'unit_profit': -1.0} for i in range(380)]
    frozen = [{'prop_id': i, 'result_status': 'WON', 'unit_profit': 1.0} for i in range(250)]
    perf = F.performance(frozen)
    payload = {'settled': 250, 'sample': [[r['prop_id'], r['result_status'], r['unit_profit']] for r in frozen], 'performance': perf, 'verdict': F.forward_verdict(perf), 'message': '測試'}
    monkeypatch.setattr(S, 'picks_with_results', lambda *args, **kwargs: latest)
    monkeypatch.setattr(T, 'load_forward_state', lambda path: {'no_game_hcp:250': payload})
    arm = _shadow_arms(c, tmp_path)[0]
    assert arm['verdict'] == payload['verdict'] and arm['shadow']['settled'] == 250
    assert arm['shadow']['roi'] == 1.0


def _shadow_db():
    c = sqlite3.connect(':memory:')
    c.row_factory = sqlite3.Row
    c.executescript('CREATE TABLE matches(id INTEGER, player_a_id INTEGER, player_b_id INTEGER); CREATE TABLE match_results(match_id INTEGER, winner_player_id INTEGER, source_provider TEXT, score_json TEXT); CREATE TABLE featured_shadow_picks(id INTEGER); CREATE TABLE featured_picks(match_date TEXT, odds REAL, prop_id INTEGER); CREATE TABLE prop_tracker(id INTEGER, result_status TEXT);')
    return c


def test_shadow_interim_reject_is_labelled_interim_with_latest_progress(tmp_path, monkeypatch):
    # max_disagree20：首 250 注 105 中 → 中期 REJECT；之後收到 380 注。判決照保留，但唔可以扮終判。
    from services.tennis_tracking import _shadow_arms
    from tennis_wc.select import featured as F, featured_shadow as S
    from tennis_wc.publish import telegram as T
    monkeypatch.setattr(S, 'ARMS', {'max_disagree20': S.ARMS['max_disagree20']})
    monkeypatch.setattr(S, 'real_arm_same_dates', lambda *args: F.performance([]))
    first = [{'prop_id': i, 'match_date': '2026-12-01', 'result_status': 'WON' if i < 105 else 'LOST',
              'unit_profit': 1.0 if i < 105 else -1.0} for i in range(250)]
    latest = first + [{'prop_id': i, 'match_date': '2026-12-02', 'result_status': 'WON', 'unit_profit': 1.0} for i in range(250, 380)]
    perf = F.performance(first)
    payload = {'settled': 250, 'sample': [[r['prop_id'], r['result_status'], r['unit_profit']] for r in first],
               'performance': perf, 'verdict': F.forward_verdict(perf), 'message': '測試'}
    assert payload['verdict'] == 'REJECT'
    monkeypatch.setattr(S, 'picks_with_results', lambda *args, **kwargs: latest)
    monkeypatch.setattr(T, 'load_forward_state', lambda path: {'max_disagree20:250': payload})
    arm = _shadow_arms(_shadow_db(), tmp_path)[0]
    assert arm['verdict'] == 'REJECT' and arm['shadow']['settled'] == 250 and arm['shadow']['roi'] == perf['roi']
    assert (arm['verdict_stage'], arm['verdict_settled'], arm['latest_settled'], arm['target']) == ('interim', 250, 380, 600)


def test_odds_cap_dashboard_uses_same_validator_as_board(tmp_path, monkeypatch):
    from services.tennis_tracking import _shadow_arms
    from tennis_wc.select import featured as F, featured_shadow as S
    from tennis_wc.publish import telegram as T
    monkeypatch.setattr(S, 'ARMS', {'no_odds_cap': S.ARMS['no_odds_cap']})
    monkeypatch.setattr(S, 'picks_with_results', lambda *args, **kwargs: [])
    monkeypatch.setattr(S, 'gate_inputs', lambda *a: {'live': [], 'shadow': [], 'paired_days': []})
    monkeypatch.setattr(F, 'gate_comparison', lambda *a, **kw: {'verdict': 'GATE_HURTS', 'ci_low': -2.0, 'ci_high': -1.0,
                                                                'live_settled': 340, 'paired_days': 20, 'days': 18})
    state = {}
    monkeypatch.setattr(T, 'load_forward_state', lambda path: state)
    full = {'verdict': '建議撤回 cap3（等 Kelvin）', 'settled': 300, 'message': 'm',
            'comparison': {'live_settled': 300, 'ci_low': -2.0, 'ci_high': -1.0}}
    # 舊格式（得 verdict／settled／sent_at）同「保留」但 CI [-2,-1]：總板判殘缺，dashboard 唔可以照顯示「保留」
    for bad in ({'verdict': '保留', 'settled': 300, 'sent_at': '2026-12-20T00:00:00Z'}, {**full, 'verdict': '保留'}):
        state['no_odds_cap:300'] = bad
        arm = _shadow_arms(_shadow_db(), tmp_path)[0]
        assert arm['verdict'] is None and '凍結判決' in arm['verdict_note']
    # 有效凍結：判決用凍結內容，進度係判決時 300 注；最新帳本 340 另列
    state['no_odds_cap:300'] = full
    original_stop = S.stop_note
    for day, note in (
        ("2026-12-28", ""),
        ("2026-12-29", "已停（K253，2026-12-29 起唔再收新注；紀錄保留）"),
    ):
        monkeypatch.setattr(S, "stop_note", lambda arm, state=None: original_stop(arm, state, as_of=day))
        arm = _shadow_arms(_shadow_db(), tmp_path)[0]
        assert arm['verdict'] == full['verdict'] and arm['verdict_stage'] == 'final'
        assert (arm['progress']['settled'], arm['verdict_settled'], arm['latest_settled']) == (300, 300, 340)
        assert (arm['verdict_note'] or "") == note


def test_shadow_frozen_comparison_never_uses_latest_baseline(tmp_path, monkeypatch):
    from services.tennis_tracking import _shadow_arms
    from tennis_wc.select import featured as F, featured_shadow as S
    from tennis_wc.publish import telegram as T
    c = sqlite3.connect(':memory:')
    c.row_factory = sqlite3.Row
    c.executescript('CREATE TABLE featured_shadow_picks(id INTEGER); CREATE TABLE featured_picks(match_date TEXT, odds REAL, prop_id INTEGER); CREATE TABLE prop_tracker(id INTEGER, result_status TEXT);')
    monkeypatch.setattr(S, 'ARMS', {'cap3': S.ARMS['cap3']})
    shadow = [{'prop_id': i, 'result_status': 'WON', 'unit_profit': 1.0} for i in range(250)]
    perf = F.performance(shadow)
    baseline = F.performance([{'result_status': 'LOST', 'unit_profit': -1.0}])
    payload = {'settled': 250, 'sample': [[r['prop_id'], r['result_status'], r['unit_profit']] for r in shadow], 'performance': perf, 'verdict': F.forward_verdict(perf), 'message': '測試', 'baseline': baseline}
    monkeypatch.setattr(S, 'picks_with_results', lambda *args, **kwargs: [])
    monkeypatch.setattr(S, 'real_arm_same_dates', lambda *args: F.performance([]))
    monkeypatch.setattr(T, 'load_forward_state', lambda path: {'cap3:250': payload})
    assert _shadow_arms(c, tmp_path)[0]['real_same_dates']['roi'] == -1.0
    del payload['baseline']
    assert _shadow_arms(c, tmp_path)[0]['real_same_dates']['roi'] is None


def test_special_gate_frozen_verdict_has_no_shadow_validation_note(tmp_path, monkeypatch):
    from services.tennis_tracking import _shadow_arms
    from tennis_wc.select import featured as F, featured_shadow as S
    from tennis_wc.publish import telegram as T
    monkeypatch.setattr(S, 'ARMS', {'no_data_gate': S.ARMS['no_data_gate']})
    monkeypatch.setattr(S, 'picks_with_results', lambda *a, **kw: [])
    monkeypatch.setattr(S, 'gate_inputs', lambda *a: {'live': [], 'shadow': [], 'paired_days': []})
    monkeypatch.setattr(F, 'gate_comparison', lambda *a, **kw: {'verdict': None, 'live_settled': 600, 'paired_days': 0, 'days': 0})
    state = {'no_data_gate:600': {'verdict': 'UNDECIDED', 'settled': 600, 'comparison': {}, 'message': 'm'}}
    monkeypatch.setattr(T, 'load_forward_state', lambda path: state)
    original_stop = S.stop_note
    for day, note in (
        ("2026-12-28", ""),
        ("2026-12-29", "已停（K253，2026-12-29 起唔再收新注；紀錄保留）"),
    ):
        monkeypatch.setattr(S, "stop_note", lambda arm, state=None: original_stop(arm, state, as_of=day))
        arm = _shadow_arms(_shadow_db(), tmp_path)[0]
        assert arm['verdict'] == 'UNDECIDED'
        assert (arm['verdict_note'] or "") == note


def test_max20_dashboard_uses_frozen_note_and_final_comparison(tmp_path, monkeypatch):
    from services.tennis_tracking import _shadow_arms
    from tennis_wc.select import featured as F, featured_shadow as S
    from tennis_wc.publish import telegram as T
    monkeypatch.setattr(S, 'ARMS', {'pre_max20': S.ARMS['pre_max20']})
    monkeypatch.setattr(S, 'picks_with_results', lambda *a, **kw: [])
    monkeypatch.setattr(S, 'paired_days', lambda *a: [])
    monkeypatch.setattr(S, '_max20_runs', lambda *a: [])
    cmp = {'live': {'settled': 2500}, 'shadow': {}, 'paired_days': 100, 'days': 99,
           'verdict_note': '未分到，維持現狀'}
    state = {F.max20_state_key(2500): {'settled': 2500, 'verdict': '保留', 'comparison': cmp}}
    monkeypatch.setattr(T, 'load_forward_state', lambda path: state)
    def unexpected(*args):
        raise AssertionError('recomputed frozen comparison')
    monkeypatch.setattr(S, 'live_max20_comparison', unexpected)
    arm = _shadow_arms(_shadow_db(), tmp_path)[0]
    assert (arm['verdict'], arm['verdict_note'], arm['verdict_stage']) == ('保留', cmp['verdict_note'], 'final')
    # Prior frozen verdicts have no note and keep their original wording.
    del cmp['verdict_note']
    state[F.max20_state_key(2500)]['verdict'] = '建議撤回'
    arm = _shadow_arms(_shadow_db(), tmp_path)[0]
    assert arm['verdict'] == '建議撤回' and not arm['verdict_note']


def test_shadow_description_is_independent_of_first_arm_target():
    import subprocess
    template = (Path(__file__).resolve().parents[1] / 'static_template.html').read_text()
    function = template[template.index('function tennisShadowArms()'):template.index('function renderTennisWorkspace()')]
    script = "const esc=x=>String(x); let arms=[]; const tennisTrackingFeed=()=>({shadow_arms:arms});\n" + function + "\n" + """
for (const target of [250, 600]) {
  arms = [{name:'cap3', target, shadow:{settled:250}, verdict:'CONTINUE_TO_600', verdict_stage:'interim', verdict_settled:250, latest_settled:250},
          {name:'no_game_hcp',target:250,shadow:{settled:192}}];
  const html = tennisShadowArms();
  if (!html.includes('cap3 於 250 注終止收集') || !html.includes('192／250')) process.exit(1);
}
"""
    subprocess.run(['node', '-e', script], check=True)


def test_ml_trial_export_and_template_follow_switch_and_model(tmp_path, monkeypatch):
    import html
    import subprocess
    root = Path(__file__).resolve().parents[1]
    monkeypatch.syspath_prepend(str(root.parent / "tennis-wong-choi/src"))
    from tennis_wc.model import ml_alone

    db = tmp_path / "db"
    database(db).close()
    template = (root / "static_template.html").read_text()
    render = template[template.index('function renderTennisWorkspace()'):template.index('function renderSportsWorkspace(')]
    # Exercise the real workspace renderer with the exported feed, without opening a browser.
    escape = template[template.index('function esc(s)'):template.index('function renderSilk(')]
    script = escape + """
const tracking=JSON.parse(process.argv[1]), tennisTrackingFeed=()=>tracking;
const sydneyToday=()=>'', tennisCurrentDay=sydneyToday, tennisNoPickText=sydneyToday;
const sportsRecords=()=>[], tennisNativeRows=sportsRecords, tennisSelectRows=sportsRecords, tennisRows=sportsRecords;
const tennisDashboard=()=>'', tennisShadowArms=tennisDashboard, tennisPredictions=tennisDashboard, renderSportsArchive=tennisDashboard;
const tennisKind='', tennisState='', tennisSearch='', tennisLimit=50;
let activeSportsTab='history';
""" + render + """
for (activeSportsTab of ['history', 'archive']) console.log(JSON.stringify(renderTennisWorkspace()));
"""
    for switch, model, visible in [("1", {}, True), ("0", {}, False), ("1", None, False), ("1", {}, True)]:
        monkeypatch.setenv(ml_alone.SWITCH, switch)
        monkeypatch.setattr(ml_alone, "load", lambda: (model, None))
        tracking = export_tennis_tracking(db, log_dir=tmp_path)
        assert tracking["status"] == "valid"
        assert ("ml_alone_trial" in tracking) == visible
        if visible:
            assert tracking["ml_alone_trial"] == {"label": ml_alone.LABEL, "tooltip": ml_alone.TOOLTIP}
        pages = subprocess.check_output(["node", "-e", script, json.dumps(tracking)], text=True)
        pages = pages.splitlines()
        assert len(pages) == 2
        for page in pages:
            markup = html.unescape(json.loads(page))
            assert (ml_alone.LABEL in markup) == visible
            assert (f'title="{ml_alone.TOOLTIP}"' in markup) == visible
