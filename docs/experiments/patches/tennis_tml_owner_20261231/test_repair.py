import hashlib
import json
from pathlib import Path
import sqlite3
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import repair  # noqa: E402  (also puts tennis-wong-choi/src on sys.path)

TML, SACK = repair.TML, repair.SACKMANN
from tennis_wc.model.elo_builder import TENNISEXPLORER_PROVIDER as TENNISEXPLORER  # noqa: E402
T1, T2, T3 = "2024-9001", "2024-9002", "2024-9003"
NOW = "2024-01-09T00:00:00Z"
PLAYERS = {1203: "Martin Krumich", 25600: "Mats Rosenkranz", 500: "Alpha One", 501: "Bravo Two",
           502: "Charlie Three", 503: "Delta Four", 504: "Echo Five", 999: "Zulu Nine",
           246: "Jerome Kym", 291: "Moez Echargui", 4: "Aleksandr Shevchenko", 5366: "Jordan Lee",
           1208: "Giles Hussey", 1829: "Diego Dedura", 249: "Calvin Hemery", 1181: "Other Guy",
           1173: "Nicolas Andrade", 1178: "Alastair Gray", 1197: "Harry Wendelken", 1192: "Petr Brunclik",
           4108: "Four One", 1190: "Liam Broady", 1207: "Mathys Erhard", 4202: "Four Two",
           1180: "Toby Samuel", 4099: "Cannon Kingsley"}
KEYS = {"A1": 500, "B2": 501, "C3": 502, "D4": 503, "E5": 504, "KY1": 246, "JL1": 5366, "SH4": 4,
        "HE1": 249, "AN1": 1173, "FO1": 4108, "FT1": 4202}
# 錯綁：entity_name 係原檔名，internal_entity_id 係錯人（入庫因此扣起）
WRONG = {"RH62": 1203, "K0FY": 1203, "EA13": 246, "D0LJ": 1208, "B0OV": 1197, "E0AC": 1190, "K0DB": 1180}
SRC = {"RH62": "Mats Rosenkranz", "K0FY": "Mats Rosenkranz", "EA13": "Moez Echargui", "D0LJ": "Diego Dedura",
       "B0OV": "Petr Brunclik", "E0AC": "Mathys Erhard", "K0DB": "Cannon Kingsley"}
ROS, KRU, ECH = ("RH62", "Mats Rosenkranz"), ("K0FY", "Martin Krumich"), ("EA13", "Moez Echargui")
A1, B2, C3, D4, E5 = (("A1", "Alpha One"), ("B2", "Bravo Two"), ("C3", "Charlie Three"), ("D4", "Delta Four"),
                      ("E5", "Echo Five"))


def item(tourney, num, rnd, w, l, date="20240108", score="6-4 6-4"):
    return dict(tourney_id=tourney, tourney_date=date, match_num=str(num), round=rnd, best_of="3", score=score,
                tourney_level="C", surface="Hard", winner_id=w[0], winner_name=w[1], loser_id=l[0], loser_name=l[1])


ITEMS = [
    item(T1, 1, "R32", ROS, A1),          # 正常搬
    item(T1, 2, "R16", B2, ROS),          # 錯人喺輸方
    item(T1, 3, "R32", KRU, C3),          # Krumich 自己嘅場
    item(T1, 4, "R32", KRU, D4),
    item(T1, 5, "R32", KRU, E5),
    item(T2, 1, "R32", ROS, D4),
    item(T1, 9, "R32", A1, C3),           # 另一場號、同一球員、原檔證據唔同 → 唔准撤
]


def add_row(conn, raw, tourney, num, side, player, opp, *, won, date="2024-01-08", rnd="R32", provider=TML):
    ref = f"ATP-{tourney}-{num}-{side}" if provider == TML else f"sack-{tourney}-{num}-{side}"
    conn.execute("""INSERT INTO player_match_history(provider_match_id,player_id,opponent_id,tour,match_date,surface,
        tournament_external_id,tournament_level,round,format,won,source_provider,raw_response_id,created_at,
        history_status) VALUES (?,?,?,'ATP',?,'hard',?,'CHALLENGER',?,'BO3',?,?,?,?,'ACTIVE')""",
                 (ref, player, opp, date, tourney, rnd, won, provider, raw, NOW))


def add_pair(conn, raw, tourney, num, w, l, **kw):
    add_row(conn, raw, tourney, num, "winner", w, l, won=1, **kw)
    add_row(conn, raw, tourney, num, "loser", l, w, won=0, **kw)


def add_modern(conn, raw, tourney, num, w, l, *, rnd="R32", date="2024-01-08"):
    """正式 upsert 建嘅一對（有事件鍵）。"""
    from tennis_wc.store.history_observations import upsert_history_observation
    for side, p, q, won in (("winner", w, l, 1), ("loser", l, w, 0)):
        upsert_history_observation(conn, dict(
            provider_match_id=f"ATP-{tourney}-{num}-{side}", player_id=p, opponent_id=q, tour="ATP", match_date=date,
            surface="hard", tournament_external_id=tourney, tournament_level="CHALLENGER", round=rnd, format="BO3",
            won=won, source_provider=TML, raw_response_id=raw, created_at=NOW), observed_at=NOW)


def bind(conn, key, pid, name):
    conn.execute("""INSERT INTO provider_entities(provider_name,entity_type,provider_entity_id,internal_entity_id,
        entity_name,confidence_score,created_at,updated_at) VALUES (?,'player',?,?,?,1,?,?)""",
                 (TML, key, pid, name, NOW, NOW))


def add_file(conn, endpoint, kind, items, entity_type="match_history"):
    from tennis_wc.sources.raw_response_store import store_raw_response
    return store_raw_response(TML, endpoint, {"kind": kind}, items, 200, entity_type, f"{kind}-x", conn=conn)


@pytest.fixture
def world(tmp_path, monkeypatch):
    db = tmp_path / "copy.db"
    for k, v in {"DATABASE_URL": f"sqlite:///{db}", "TENNIS_PROVIDER": "mock", "ODDS_PROVIDER": "mock",
                 "NEWS_PROVIDER": "mock"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(repair, "MIN_SOURCE_ROWS", 1)
    from tennis_wc.model import elo_history
    from tennis_wc.store.migrations import init_db
    init_db()
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    elo_history.ensure_schema(conn)
    for pid, name in PLAYERS.items():
        conn.execute("INSERT INTO players(id,name,tour,source_provider,created_at,updated_at) VALUES (?,?,'ATP',?,?,?)",
                     (pid, name, TML, NOW, NOW))
    for key, pid in WRONG.items():
        bind(conn, key, pid, SRC[key])
    for key, pid in KEYS.items():
        bind(conn, key, pid, PLAYERS[pid])
    # 舊一份 body 已被清（空字串），要退去同 endpoint 最新非空嗰份。
    conn.execute("""INSERT INTO raw_api_responses(provider_name,endpoint,request_url_hash,request_params_json,
        response_json,status_code,fetched_at,entity_type,entity_external_id,created_at)
        VALUES (?,'u/2024_challenger.csv','h','{}','',200,?,'match_history','CHALLENGER-2024',?)""", (TML, NOW, NOW))
    old = conn.execute("SELECT max(id) FROM raw_api_responses").fetchone()[0]
    latest = add_file(conn, "u/2024_challenger.csv", "CHALLENGER", ITEMS)
    add_pair(conn, old, T1, 1, 1203, 500)
    add_pair(conn, old, T1, 2, 501, 1203, rnd="R16")
    for n, opp in ((3, 502), (4, 503), (5, 504)):
        add_pair(conn, old, T1, n, 1203, opp)
    add_pair(conn, old, T2, 1, 1203, 503)
    add_pair(conn, old, T1, 9, 500, 502)
    conn.commit()
    conn.close()
    n = iter(range(100))

    def open_():
        c = sqlite3.connect(db)
        c.row_factory = sqlite3.Row
        return c

    def paths():
        i = next(n)
        return dict(receipt=tmp_path / f"r{i}.json", backup=tmp_path / f"b{i}.db")
    return dict(db=db, open=open_, raw=old, latest=latest, tmp=tmp_path, paths=paths)


def apply(world, **kw):
    p = world["paths"]()
    return repair.run(world["db"], apply=True, receipt=p["receipt"], backup=p["backup"], **kw), p


def cli(world, *extra):
    p = world["paths"]()
    return repair.main(["--db", str(world["db"]), "--apply", "--receipt", str(p["receipt"]),
                        "--backup", str(p["backup"]), *extra]), p


def active(conn, tourney, num, rnd=None, provider=TML):
    like = f"ATP-{tourney}-{num}-%" if provider == TML else f"sack-{tourney}-{num}-%"
    return [tuple(r) for r in conn.execute("""SELECT player_id,opponent_id,won FROM player_match_history
        WHERE tournament_external_id=? AND coalesce(source_match_ref,provider_match_id) LIKE ?
        AND history_status='ACTIVE' AND source_provider=? AND (? IS NULL OR round=?) ORDER BY won DESC""",
                                           (tourney, like, provider, rnd, rnd))]


def rows_of(conn, pid, tourney, rnd):
    return conn.execute("""SELECT count(*) FROM player_match_history WHERE player_id=? AND tournament_external_id=?
        AND round=? AND history_status='ACTIVE' AND player_id<>opponent_id""", (pid, tourney, rnd)).fetchone()[0]


def snapshot(conn):
    return (tuple(conn.execute("SELECT count(*),group_concat(id||history_status||player_id||opponent_id||"
                               "provider_match_id) FROM (SELECT * FROM player_match_history ORDER BY id)").fetchone()),
            conn.execute("SELECT count(*) FROM history_observations").fetchone()[0],
            conn.execute("SELECT group_concat(provider_entity_id||internal_entity_id||entity_name) "
                         "FROM (SELECT * FROM provider_entities ORDER BY id)").fetchone()[0],
            conn.execute("SELECT group_concat(id||':'||coalesce(overall_elo,'-')) FROM players").fetchone()[0],
            conn.execute("SELECT count(*) FROM player_elo_history").fetchone()[0],
            conn.execute("SELECT count(*) FROM player_elo_history_v2").fetchone()[0])


def receipt_of(p):
    return json.loads(p["receipt"].read_text())


def binding_of(conn, key):
    return tuple(conn.execute("""SELECT internal_entity_id,entity_name FROM provider_entities WHERE provider_name=?
        AND provider_entity_id=?""", (TML, key)).fetchone())


def no_new_rows_on_official_ingest(conn, items, raw):
    from tennis_wc.sources import ingest_sackmann
    before = snapshot(conn)[:2]
    ingest_sackmann._ingest_rows("ATP", items, raw, provider=TML, dedup_against_provider=SACK)
    return snapshot(conn)[:2] == before


# ---------------------------------------------------------------- 正常搬、對手行、綁定、備份

def test_dry_run_then_apply_moves_whole_matches(world):
    c = world["open"]()
    before = snapshot(c)
    dry = repair.run(world["db"])
    assert snapshot(c) == before and dry["status"] == "dry_run"
    assert dry["summary"]["verified"] == ["K0FY", "RH62"] and dry["summary"]["matches_done"] == 6

    out, p = apply(world)
    assert out["status"] == "committed" and not out["problems"]
    assert active(c, T1, 1) == [(25600, 500, 1), (500, 25600, 0)]
    assert active(c, T1, 2) == [(501, 25600, 1), (25600, 501, 0)]        # 對手嗰行都指返正主
    assert active(c, T2, 1) == [(25600, 503, 1), (503, 25600, 0)]
    for n in (3, 4, 5):
        assert active(c, T1, n)[0][:2] == (1203, [502, 503, 504][n - 3])  # Krumich 自己嘅場仍然係佢
    assert active(c, T1, 9) == [(500, 502, 1), (502, 500, 0)]             # 另一場號原檔證據唔同，冇撤
    for ref in (f"ATP-{T1}-1", f"ATP-{T1}-2", f"ATP-{T2}-1"):
        new = c.execute("""SELECT * FROM player_match_history WHERE history_status='ACTIVE' AND source_match_ref LIKE ?""",
                        (ref + "-%",)).fetchall()
        assert len(new) == 2 and len({r["canonical_event_key"] for r in new}) == 1 and new[0]["canonical_event_key"]
        for r in new:
            old = c.execute("SELECT * FROM player_match_history WHERE id=?", (r["supersedes_history_id"],)).fetchone()
            assert old["history_status"] == "SUPERSEDED" and "::retired::" in old["provider_match_id"]
            assert old["won"] == r["won"]
            linked = c.execute("""SELECT payload_json FROM history_observations WHERE history_id=?
                AND observation_kind='SUPERSEDES_LINKED'""", (r["id"],)).fetchone()
            assert json.loads(linked[0])["supersedes_history_id"] == old["id"]
    assert c.execute("SELECT count(*) FROM player_match_history WHERE id<=?",
                     (out["before_counts"]["history_max"],)).fetchone()[0] == out["before_counts"]["history"]
    assert binding_of(c, "RH62") == (25600, "Mats Rosenkranz") and binding_of(c, "K0FY") == (1203, "Martin Krumich")
    assert binding_of(c, "A1") == (500, "Alpha One")                     # 其他綁定冇郁
    rc = receipt_of(p)
    assert rc["status"] == "committed" and rc["elo_todo"]
    res = rc["summary"]["residual"]["1203/RH62"]
    assert res["before"]["confirmed"] == 3 and res["after"] == {"confirmed": 0, "unverified_date": 0}
    assert hashlib.sha256(p["backup"].read_bytes()).hexdigest() == rc["backup"]["sha256"]
    bk = sqlite3.connect(p["backup"])
    assert snapshot(bk) == before
    assert no_new_rows_on_official_ingest(c, ITEMS[:6], world["latest"])   # T1-9 係未升級嘅舊行，唔關今次


def test_target_already_has_pair_and_split_dates_7916_8(world):
    c = world["open"]()
    T79 = "2025-7916"
    raw = add_file(c, "u/2025_challenger.csv", "CHALLENGER", [item(T79, 8, "R32", ROS, C3, "20250310")])
    add_modern(c, world["raw"], T79, 8, 25600, 502, date="2025-03-10")    # 正確一對已存在（舊原檔）
    add_row(c, raw, T79, 8, "winner", 1203, 502, won=1, date="2025-03-10")
    add_row(c, raw, T79, 8, "loser", 502, 1203, won=0, date="2025-03-12")  # 另一視角日期唔同
    c.commit()
    out, _ = apply(world)
    assert out["status"] == "committed"
    assert active(c, T79, 8) == [(25600, 502, 1), (502, 25600, 0)]
    assert rows_of(c, 25600, T79, "R32") == 1 and rows_of(c, 502, T79, "R32") == 1
    gone = [r["before"] for r in out["changes"]["retired"] if r["before"]["tournament_external_id"] == T79]
    # 掛錯嗰對一定退役；正確舊對欄位較少，正式 upsert 會更新成新一對
    assert {(r["player_id"], r["opponent_id"], r["match_date"]) for r in gone} >= {(1203, 502, "2025-03-10"), (502, 1203, "2025-03-12")}
    assert all({r["player_id"], r["opponent_id"]} <= {1203, 502, 25600} for r in gone)


def test_418_13_q1_old_row_with_wrong_opponent(world):
    c = world["open"]()
    T418 = "2026-418"
    raw = add_file(c, "u/atp_quali/2026_atp_quali.csv", "ATP_QUALI",
                   [item(T418, 13, "Q1", ECH, ("JL1", "Jordan Lee"), "20260105", "7-5 6-1")])
    add_modern(c, raw, T418, 13, 291, 4, rnd="Q1", date="2026-01-05")     # 舊行：對手 4（實為 Shevchenko）
    add_pair(c, raw, T418, 13, 246, 5366, rnd="Q1", date="2026-01-05")    # EA13 掛錯 246
    c.commit()
    out, _ = apply(world)
    assert out["status"] == "committed" and "EA13" in out["summary"]["verified"]
    assert active(c, T418, 13) == [(291, 5366, 1), (5366, 291, 0)]
    assert rows_of(c, 291, T418, "Q1") == 1 and rows_of(c, 4, T418, "Q1") == 0 and rows_of(c, 246, T418, "Q1") == 0


def test_2833_r32_wrong_opponents_and_moved_dates(world):
    c = world["open"]()
    T = "2026-2833"
    items = [item(T, 6, "R32", ("D0LJ", "Diego Dedura"), ("HE1", "Calvin Hemery"), "20260304"),
             item(T, 12, "R32", ROS, ("AN1", "Nicolas Andrade"), "20260304"),
             item(T, 13, "R32", ("FO1", "Four One"), ("B0OV", "Petr Brunclik"), "20260305"),
             item(T, 19, "R32", ("FT1", "Four Two"), ("E0AC", "Mathys Erhard"), "20260305")]
    raw = add_file(c, "u/2026.csv", "ATP_MAIN", items)
    start = "2026-03-02"                                                   # 舊行用賽事開始日
    add_row(c, raw, T, 6, "loser", 249, 1181, won=0, date=start)          # Hemery 負方行對 1181
    add_row(c, raw, T, 6, "winner", 1208, 249, won=1, date=start)
    add_row(c, raw, T, 12, "loser", 1173, 1178, won=0, date=start)        # Andrade 負方行對 1178
    add_row(c, raw, T, 12, "winner", 1178, 1173, won=1, date=start)
    add_pair(c, raw, T, 13, 4108, 1197, date=start)                        # 4108 勝方行對 1197
    add_pair(c, raw, T, 19, 4202, 1190, date=start)                        # 4202 勝方行對 1190
    add_pair(c, raw, "Some Open", 13, 4108, 1192, date="2026-03-05", rnd="R",
             provider=TENNISEXPLORER)                                      # 跨來源同一場：唔擋，只列數
    c.commit()
    out, _ = apply(world)
    assert out["status"] == "committed" and not out["problems"]
    assert out["summary"]["cross_source_overlap_new"] == 1
    assert out["cross_source_overlap"]["rows"][0]["ref"] == f"ATP-{T}-13-winner"
    assert active(c, T, 6) == [(1829, 249, 1), (249, 1829, 0)]
    assert active(c, T, 12) == [(25600, 1173, 1), (1173, 25600, 0)]
    assert active(c, T, 13) == [(4108, 1192, 1), (1192, 4108, 0)]
    assert active(c, T, 19) == [(4202, 1207, 1), (1207, 4202, 0)]
    for pid in (249, 1173, 4108, 4202, 1829, 25600, 1192, 1207):
        assert rows_of(c, pid, T, "R32") == 1, pid                         # 同一場唔會計兩次
    for pid in (1181, 1178, 1197, 1190, 1208):
        assert rows_of(c, pid, T, "R32") == 0, pid
    assert no_new_rows_on_official_ingest(c, items, raw)                   # 下次入庫零新增


def test_davis_cup_rr_and_atp_main_dedup(world):
    c = world["open"]()
    T_DC, T_AM = "2024-M-DC-2024-WG1-PO-SUI-TUN-01", "2024-0339"
    items = [item(T_DC, 2, "RR", ECH, ("KY1", "Jerome Kym"), "20240202"),
             item(T_AM, 7, "R32", ECH, A1, "20240205"),
             item(T_AM, 12, "R16", ECH, B2, "20240205")]                  # 庫入面冇 → 照建
    raw = add_file(c, "u/2024.csv", "ATP_MAIN", items)
    add_pair(c, raw, T_DC, 2, 246, 246, rnd="RR", date="2024-02-02")      # 自己對自己（EA13 解到 246）
    add_pair(c, raw, T_DC, 2, 291, 246, rnd="RR", date="2024-02-02", provider=SACK)
    add_pair(c, raw, T_AM, 7, 246, 500, date="2024-02-05")
    add_pair(c, raw, T_AM, 7, 291, 500, date="2024-02-05", provider=SACK)
    c.commit()
    out, _ = apply(world)
    assert out["status"] == "committed" and not out["problems"]
    assert active(c, T_DC, 2) == [(291, 246, 1), (246, 291, 0)]           # RR：TML 新一對代替
    assert active(c, T_DC, 2, provider=SACK) == []
    assert active(c, T_AM, 7) == []                                        # 正賽淘汰賽：入庫去重，留 Sackmann
    assert active(c, T_AM, 7, provider=SACK) == [(291, 500, 1), (500, 291, 0)]
    assert active(c, T_AM, 12) == [(291, 501, 1), (501, 291, 0)]
    assert no_new_rows_on_official_ingest(c, items, raw)


def test_k0db_625783_date_unverified_row(world):
    c = world["open"]()
    T = "2024-9005"
    raw = add_file(c, "u/k0db.csv", "CHALLENGER", [item(T, 3, "R16", ("K0DB", "Cannon Kingsley"), D4)])
    add_row(c, raw, T, 3, "winner", 1180, 503, won=1, date="2024-01-15", rnd="R16")   # 日期對唔上
    add_row(c, raw, T, 3, "loser", 503, 1180, won=0, rnd="R16")
    c.commit()
    out, _ = apply(world)
    res = out["summary"]["residual"]["1180/K0DB"]
    assert res["before"] == {"confirmed": 0, "unverified_date": 1}         # 舊口徑會當零，依家另列
    assert res["after"] == {"confirmed": 0, "unverified_date": 0}
    assert active(c, T, 3) == [(4099, 503, 1), (503, 4099, 0)]
    assert binding_of(c, "K0DB") == (4099, "Cannon Kingsley")


# ---------------------------------------------------------------- 核實失敗、扣起

@pytest.mark.parametrize("case", ["name", "hold", "other_key", "binding"])
def test_verification_failure_skips_key(world, case):
    c = world["open"]()
    if case == "name":
        c.execute("UPDATE players SET name='Somebody Else' WHERE id=25600")
    elif case == "hold":
        c.execute("CREATE TABLE player_merge_holds(player_id INTEGER PRIMARY KEY, reason TEXT NOT NULL)")
        c.execute("INSERT INTO player_merge_holds VALUES (25600,'test')")
    elif case == "other_key":
        bind(c, "ZZ9", 25600, "Not Rosenkranz")
    else:
        c.execute("UPDATE provider_entities SET internal_entity_id=999 WHERE provider_entity_id='RH62'")
    c.commit()
    expect = {"name": "目標名", "hold": "merge_holds", "other_key": "ZZ9", "binding": "現綁定"}[case]
    dry = repair.run(world["db"])
    assert "RH62" not in dry["summary"]["verified"]
    assert any(expect in r for r in dry["summary"]["skipped"]["RH62"])
    before_binding = binding_of(c, "RH62")
    apply(world)
    assert active(c, T1, 1)[0][:2] == (1203, 500)                         # 冇猜、冇搬
    assert binding_of(c, "RH62") == before_binding


def test_identity_conflict_match_is_held_not_revoked(world):
    c = world["open"]()
    items = [dict(x) for x in ITEMS]
    items[0]["loser_name"] = "Alfa Uno"                                    # A1 綁定名唔同 → 入庫扣起
    c.execute("UPDATE raw_api_responses SET response_json=? WHERE id=?", (json.dumps(items), world["latest"]))
    c.commit()
    out, _ = apply(world)
    assert out["status"] == "committed" and "RH62" in out["summary"]["verified"]
    held = [h for h in out["held"] if h["ref"] == f"ATP-{T1}-1"]
    assert len(held) == 1 and held[0]["identity_conflict"]
    assert active(c, T1, 1) == [(1203, 500, 1), (500, 1203, 0)]           # 成場唔撤銷
    assert active(c, T2, 1) == [(25600, 503, 1), (503, 25600, 0)]         # 其他場照搬
    assert out["summary"]["residual"]["1203/RH62"]["after"]["confirmed"] == 1


def test_score_mismatch_held_and_rule8_unbinds_key(world):
    c = world["open"]()
    snap = add_file(c, "u/old.csv", "CHALLENGER", [item(T3, 1, "R32", ROS, E5, score="7-6 7-6")],
                    entity_type="match_history_archive")                   # 只做證據，唔係 endpoint
    c.execute("UPDATE raw_api_responses SET response_json=? WHERE id=?",
              (json.dumps(ITEMS + [item(T3, 1, "R32", ROS, E5)]), world["latest"]))
    add_pair(c, snap, T3, 1, 1203, 504)
    c.commit()
    before = snapshot(c)
    out, _ = apply(world)
    first = out["attempts"][0]
    assert any(h[0] == f"ATP-{T3}-1" and "比分" in h[1] for h in first["held"])
    assert out["summary"]["dropped_by_rule8"] == ["RH62"]
    assert any("第 8 項" in r for r in out["summary"]["skipped"]["RH62"])
    assert out["status"] == "no_changes" and snapshot(c) == before        # K0FY 亦因 RH62 仲綁 1203 被連帶跳過
    assert binding_of(c, "RH62") == (1203, "Mats Rosenkranz")


def test_score_checked_before_official_upsert_can_retire_old_row(world):
    """舊行球員對已經啱（正式 upsert 自己認得、會先退役佢），但舊原檔比分同新原檔唔同 → 入庫前扣起。"""
    c = world["open"]()
    snap = add_file(c, "u/old.csv", "CHALLENGER", [item(T3, 1, "R32", ROS, E5, score="7-6 7-6")],
                    entity_type="match_history_archive")
    c.execute("UPDATE raw_api_responses SET response_json=? WHERE id=?",
              (json.dumps(ITEMS + [item(T3, 1, "R32", ROS, E5)]), world["latest"]))
    add_modern(c, snap, T3, 1, 25600, 504)
    c.commit()
    old_ids = [r[0] for r in c.execute("SELECT id FROM player_match_history WHERE tournament_external_id=?", (T3,))]
    out, _ = apply(world)
    assert any(h[0] == f"ATP-{T3}-1" and "比分" in h[1] for h in out["attempts"][0]["held"])
    assert [r[0] for r in c.execute("""SELECT id FROM player_match_history WHERE tournament_external_id=?
        AND history_status='ACTIVE' ORDER BY id""", (T3,))] == old_ids         # 舊一對冇被 upsert 退役


def test_players_and_rankings_not_rewritten(world):
    c = world["open"]()
    items = [dict(x, winner_rank="50", loser_rank="60", winner_rank_points="900") for x in ITEMS]
    c.execute("UPDATE raw_api_responses SET response_json=? WHERE id=?", (json.dumps(items), world["latest"]))
    c.execute("UPDATE players SET current_rank=300, raw_response_id=NULL WHERE id IN (25600,500)")
    c.commit()
    cols = ",".join(x for x in repair.player_cols(c))
    before = c.execute(f"SELECT {cols} FROM players ORDER BY id").fetchall()
    out, _ = apply(world)
    assert out["status"] == "committed" and out["summary"]["matches_done"] == 6
    assert out["summary"]["players_restored"] > 0                          # 重匯真係寫過，之後還原
    assert c.execute(f"SELECT {cols} FROM players ORDER BY id").fetchall() == before
    assert c.execute("SELECT count(*) FROM rankings_history").fetchone()[0] == 0


def test_player_restore_missing_rolls_back(world, monkeypatch):
    c = world["open"]()
    before = snapshot(c)
    monkeypatch.setattr(repair, "restore_players", lambda conn, ids=None: 0)   # 唔還原 → (c) 要擋
    code, p = cli(world)
    assert code == 2 and snapshot(c) == before
    assert any(x.startswith("(c)") for x in receipt_of(p)["invariant_problems"])


def test_rankings_write_blocked_rolls_back(world, monkeypatch):
    from tennis_wc.sources import ingest_sackmann
    c = world["open"]()
    items = [dict(x, winner_rank="50") for x in ITEMS]
    c.execute("UPDATE raw_api_responses SET response_json=? WHERE id=?", (json.dumps(items), world["latest"]))
    c.commit()
    before = snapshot(c)
    monkeypatch.setattr(repair, "skip_rank", ingest_sackmann._upsert_rank)     # 假如重匯真係寫排名
    code, p = cli(world)
    assert code == 1 and snapshot(c) == before
    rc = receipt_of(p)
    assert rc["status"] == "rolled_back" and "rankings_history is read-only" in rc["error"]
    assert c.execute("SELECT count(*) FROM rankings_history").fetchone()[0] == 0


def test_receipt_lists_exactly_db_changes(world):
    """包括正式 upsert 自己退役（LEGACY_CAPTURE）嘅舊行：收據數＝DB 實際數。"""
    c = world["open"]()
    c.execute("UPDATE raw_api_responses SET response_json=? WHERE id=?",
              (json.dumps(ITEMS + [item(T3, 7, "R32", ROS, C3)]), world["latest"]))
    add_pair(c, world["raw"], T3, 7, 25600, 502)                           # 正主舊式行（冇事件鍵）
    add_row(c, world["raw"], T3, 7, "winner", 1203, 502, won=1)            # 同場錯主行（負方同鍵，唔可以再加）
    c.commit()
    out, p = apply(world)
    assert out["status"] == "committed"
    bk = sqlite3.connect(p["backup"])
    bk.row_factory = sqlite3.Row
    was_active = {r[0] for r in bk.execute("SELECT id FROM player_match_history WHERE history_status='ACTIVE'")}
    old_max = bk.execute("SELECT max(id) FROM player_match_history").fetchone()[0]
    now_active = {r[0] for r in c.execute("SELECT id FROM player_match_history WHERE history_status='ACTIVE'")}
    created = {r[0] for r in c.execute("SELECT id FROM player_match_history WHERE id>?", (old_max,))}
    rc = receipt_of(p)
    assert {r["id"] for r in rc["changes"]["retired"]} == was_active - now_active
    assert {r["id"] for r in rc["changes"]["created"]} == created
    assert rc["summary"]["rows_retired"] == len(was_active - now_active)
    assert rc["summary"]["rows_created"] == len(created)
    legacy = {r[0] for r in bk.execute("""SELECT id FROM player_match_history WHERE tournament_external_id=?
        AND player_id=25600""", (T3,))}
    assert legacy <= {r["id"] for r in rc["changes"]["retired"]}           # 上輪漏記嘅類型
    for r in rc["changes"]["retired"]:
        old = bk.execute("SELECT * FROM player_match_history WHERE id=?", (r["id"],)).fetchone()
        assert {k: old[k] for k in old.keys()} == r["before"]                # 舊值同備份逐欄一致
    assert "逐行" not in rc["restore"] and "整庫備份" in rc["restore"]


def test_unexpected_error_rolls_back_not_held(world, monkeypatch):
    c = world["open"]()
    before = snapshot(c)
    real = repair.ingest

    def flaky(conn, src, now):
        if src["ref"] == f"ATP-{T2}-1":
            raise sqlite3.OperationalError("disk I/O error")
        return real(conn, src, now)
    monkeypatch.setattr(repair, "ingest", flaky)
    code, p = cli(world)
    assert code == 1 and snapshot(c) == before
    rc = receipt_of(p)
    assert rc["status"] == "rolled_back" and "disk I/O error" in rc["error"]


def test_data_mismatch_value_error_is_held(world, monkeypatch):
    real = repair.ingest

    def picky(conn, src, now):
        if src["ref"] == f"ATP-{T2}-1":
            raise ValueError("cross-provider winner conflict for identified history event")
        return real(conn, src, now)
    monkeypatch.setattr(repair, "ingest", picky)
    out, _ = apply(world)
    assert any(h[0] == f"ATP-{T2}-1" and "cross-provider" in h[1] for h in out["attempts"][0]["held"])


def test_other_value_error_is_not_held(world, monkeypatch):
    c = world["open"]()
    before = snapshot(c)

    def buggy(conn, src, now):
        raise ValueError("bug")
    monkeypatch.setattr(repair, "ingest", buggy)
    code, p = cli(world)
    assert code == 1 and snapshot(c) == before and receipt_of(p)["status"] == "rolled_back"


def test_interrupt_after_commit_is_commit_unknown(world, monkeypatch, capsys):
    c = world["open"]()

    def commit_then_interrupt(conn):
        conn.execute("COMMIT")
        raise KeyboardInterrupt
    monkeypatch.setattr(repair, "_commit", commit_then_interrupt)
    code, p = cli(world)
    assert code == 4 and '"commit_unknown"' in capsys.readouterr().out
    assert receipt_of(p)["status"] == "commit_unknown"
    assert active(c, T1, 1)[0][0] == 25600                                 # 實際已提交


# ---------------------------------------------------------------- 冪等、不變量、收據

def test_second_run_makes_zero_changes(world):
    test_2833_r32_wrong_opponents_and_moved_dates(world)
    c = world["open"]()
    before = snapshot(c)
    out, _ = apply(world)
    assert out["status"] == "no_changes" and snapshot(c) == before
    assert out["summary"]["binding_changes"] == 0 and out["summary"]["rows_retired"] == 0
    assert out["summary"]["rows_created"] == 0 and out["summary"]["rows_updated_in_place"] == 0


def test_new_duplicate_group_rolls_back(world, monkeypatch):
    c = world["open"]()
    before = snapshot(c)
    monkeypatch.setattr(repair, "supersede", lambda *a, **k: None)         # 錯行留低 ACTIVE
    code, p = cli(world)
    assert code == 2 and snapshot(c) == before
    rc = receipt_of(p)
    assert rc["status"] == "rolled_back" and any(x.startswith("(a)") for x in rc["invariant_problems"])


def test_replay_change_rolls_back(world, monkeypatch):
    c = world["open"]()
    before = snapshot(c)
    real_ingest, real_replay, state = repair.ingest, repair.replay, {"replay": False}

    def fake_ingest(conn, src, now):                                       # 修正時假裝去重、冇建行
        if state["replay"]:
            return real_ingest(conn, src, now)
        return dict(skipped_duplicates=1, skipped_invalid_identities=0)

    def spy_replay(*a, **k):
        state["replay"] = True
        return real_replay(*a, **k)
    monkeypatch.setattr(repair, "ingest", fake_ingest)
    monkeypatch.setattr(repair, "replay", spy_replay)
    code, p = cli(world)
    assert code == 2 and snapshot(c) == before
    assert any(x.startswith("(b)") for x in receipt_of(p)["invariant_problems"])


def test_receipt_failure_after_commit(world, monkeypatch, capsys):
    c = world["open"]()
    real = repair._write

    def flaky(path, data):
        if data.get("status") == "committed":
            raise OSError("No space left on device")
        return real(path, data)
    monkeypatch.setattr(repair, "_write", flaky)
    code, p = cli(world)
    assert code == 3 and '"committed_receipt_failed"' in capsys.readouterr().out
    assert active(c, T1, 1)[0][0] == 25600                                 # DB 已提交
    assert receipt_of(p)["status"] == "started"


def test_commit_failure_rolls_back(world, monkeypatch):
    c = world["open"]()
    before = snapshot(c)

    def boom(conn):
        raise sqlite3.OperationalError("disk I/O error")
    monkeypatch.setattr(repair, "_commit", boom)
    code, p = cli(world)
    assert code == 1 and snapshot(c) == before and receipt_of(p)["status"] == "rolled_back"


def test_paths_must_be_distinct_and_new(world):
    c = world["open"]()
    before = snapshot(c)
    t = world["tmp"]
    with pytest.raises(ValueError):
        repair.run(world["db"], apply=True, receipt=t / "run.json", backup=t / "run.json.tmp")
    with pytest.raises(ValueError):
        repair.run(world["db"], apply=True, receipt=t / "x.json", backup=world["db"])
    (t / "b.db").write_bytes(b"x")
    with pytest.raises(FileExistsError):
        repair.run(world["db"], apply=True, receipt=t / "y.json", backup=t / "b.db")
    with pytest.raises(SystemExit):
        repair.main(["--db", str(world["db"]), "--apply", "--receipt", str(t / "z.json")])
    assert snapshot(c) == before
    assert not any((t / n).exists() for n in ("run.json", "run.json.tmp", "x.json", "y.json", "z.json"))


# ---------------------------------------------------------------- Elo

def test_rebuild_elo_even_without_moves(world):
    c = world["open"]()
    c.execute("UPDATE players SET overall_elo=1700.0 WHERE id=999")        # 一直冇賽果
    c.commit()
    apply(world)
    assert c.execute("SELECT count(*) FROM player_elo_history").fetchone()[0] == 0
    out, p = apply(world, rebuild=True)
    assert out["status"] == "committed" and out["summary"]["rows_retired"] == 0
    assert out["elo_rebuilt"]["winner_rows_processed"] == 7
    assert c.execute("SELECT count(*) FROM player_elo_history WHERE player_id=25600").fetchone()[0] > 0
    rc = receipt_of(p)
    assert {x["player_id"] for x in rc["elo_rebuilt"]["no_results_players"]} >= {999}


def test_elo_failure_midway_rolls_back_everything(world, monkeypatch):
    from tennis_wc.model import elo_history
    c = world["open"]()
    before = snapshot(c)

    def broken(conn, rows):
        conn.execute("DELETE FROM player_elo_history_v2")
        raise RuntimeError("v2 write failed")
    monkeypatch.setattr(elo_history, "replace_post_match", broken)
    code, p = cli(world, "--rebuild-elo")
    assert code == 1 and snapshot(c) == before
    assert receipt_of(p)["status"] == "rolled_back"
