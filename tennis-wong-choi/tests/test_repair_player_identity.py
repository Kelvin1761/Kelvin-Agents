from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

import pytest

from conftest import configure_test_db
from tennis_wc.model.elo_history import ensure_schema
from tennis_wc.sources.identity import ensure_identity_schema
from tennis_wc.sources.raw_response_store import store_raw_response
from tennis_wc.store.db import get_connection
from tennis_wc.store.history_observations import upsert_history_observation
from tennis_wc.store.migrations import init_db

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))


@pytest.fixture
def incident(tmp_path, monkeypatch):
    path = configure_test_db(tmp_path, monkeypatch)
    init_db()
    with get_connection() as c:
        ensure_identity_schema(c)
        ensure_schema(c)
        for pid, name, parent in [(1180, 'Toby Samuel', None), (18527, 'Stefan Kozlov', 1180),
                                  (471, 'Joao Lucas Reis Da Silva', None), (1662, 'Joao Silva', 471),
                                  (11, 'Opposing Player', None)]:
            c.execute("INSERT INTO players(id,name,tour,source_provider,created_at,updated_at,canonical_player_id) "
                      "VALUES (?,?,'ATP','test','old','old',?)", (pid, name, parent))
        for parent, name, child, child_name in [(1180, 'Stefan Kozlov', 18527, 'Stefan Kozlov'),
                                               (471, 'Joao Lucas Reis Da Silva', 1662, 'Joao Silva')]:
            c.execute("INSERT INTO player_merge_log(canonical_player_id,canonical_name,duplicate_id,duplicate_name,merged_at) "
                      "VALUES (?,?,?,?,'2026-08-26')", (parent, name, child, child_name))
            c.execute("INSERT INTO player_aliases(alias_norm,canonical_player_id,source) VALUES (?,?,'merge')",
                      (child_name.lower(), parent))
        import base64
        import hashlib
        from tennis_wc.store.ranking_reads import ATP_PDF_URL
        sha = hashlib.sha256(b"test-pdf").hexdigest()
        capture = store_raw_response("composite", "/rankings/source-evidence", {}, {"captures": [
            dict(url=ATP_PDF_URL, sha256=sha, content_base64=base64.b64encode(b"test-pdf").decode())]}, 200, conn=c)
        published = []
        for rank, name in enumerate(("Toby Samuel", "Stefan Kozlov", "Joao Silva", "Joao Lucas Reis Da Silva"), 1):
            published.append(dict(player_name=name, player_id="atp_pdf:" + name.lower().replace(" ", "-"), tour="ATP",
                                  ranking_date="2026-12-28", rank=rank, raw=dict(source="atp_official_numeric_pdf",
                                  source_ranking_date="2026-12-28", source_url=ATP_PDF_URL, source_pdf_sha256=sha,
                                  source_capture_raw_id=capture)))
        store_raw_response("composite", "/rankings", {}, published, 200, "ranking", "ATP", conn=c)
        for num, name, target in [(1, "Stefan Kozlov", 1180), (2, "Toby Samuel", 1180), (3, "Joao Silva", 471),
                                  (4, None, 1180), (5, "Stefan Kozlov", 1180)]:
            day = f"2020-01-0{num}"
            row = dict(tourney_date=day.replace("-", ""), tourney_id=f"2020-Test{num}", match_num=str(num),
                       winner_name=name, loser_name="Opposing Player", round="R32")
            rows = [row] if name else []
            if num == 5:
                rows.append(dict(row, winner_name="Toby Samuel"))
            rid = store_raw_response("tennismylife_history", "season.csv", {}, rows, 200, conn=c)
            for won in (0, 1):
                upsert_history_observation(c, dict(
                    player_id=target if won else 11, opponent_id=11 if won else target, won=won,
                    provider_match_id=f"ATP-2020-Test{num}-{num}-" + ("winner" if won else "loser"),
                    tournament_external_id=f"2020-Test{num}", tournament_level="CHALLENGER", round="R32", format="BO3",
                    match_date=day, surface="hard", tour="ATP", raw_response_id=rid, source_provider="tennismylife_history"))
    return path


def test_two_splits_atomic_rebuild_and_rollback(incident, tmp_path):
    import repair_player_identity as repair
    before = sqlite3.connect(incident).execute("SELECT player_id,opponent_id,provider_match_id FROM player_match_history ORDER BY id").fetchall()
    out = repair.run(incident)
    assert out["summary"]["history_moves"] == 4
    assert out["summary"]["history_unproven"] == 4
    receipt = tmp_path / "repair.json"
    applied = repair.run(incident, receipt=receipt, apply=True)
    assert applied["rebuilt"]["elo_history_v2_rows"] > 0
    assert repair.run(incident)["summary"]["history_moves"] == 0
    with get_connection() as c:
        assert c.execute("SELECT COUNT(*) FROM player_match_history WHERE player_id=18527 AND won=1").fetchone()[0] == 1
        assert c.execute("SELECT count(*) FROM player_elo_history_v2 WHERE player_id=18527").fetchone()[0] > 0
        assert c.execute("SELECT matches FROM player_bo_format_stats WHERE player_id=18527 AND time_window='CAREER'").fetchone()[0] == 1
    c.close()
    repair.rollback(incident, receipt)
    with get_connection() as c:
        assert [tuple(r) for r in c.execute("SELECT player_id,opponent_id,provider_match_id FROM player_match_history ORDER BY id")] == before
        assert c.execute("SELECT canonical_player_id FROM players WHERE id=1662").fetchone()[0] == 471


def test_database_failure_aborts_whole_repair(incident, tmp_path):
    import repair_player_identity as repair
    with get_connection() as c:
        c.execute("CREATE TRIGGER fail_rating BEFORE INSERT ON player_elo_history_v2 BEGIN SELECT RAISE(ABORT,'simulated'); END")
    with pytest.raises(sqlite3.IntegrityError, match="simulated"):
        repair.run(incident, apply=True, receipt=tmp_path / "receipt.json")
    failed = json.loads((tmp_path / "receipt.json").read_text())
    assert failed["status"] == "failed" and "simulated" in failed["error"]
    assert repair.file_hash(Path(failed["backup"])) == failed["backup_sha256"]
    with get_connection() as c:
        assert c.execute("SELECT canonical_player_id FROM players WHERE id=18527").fetchone()[0] == 1180
        assert c.execute("SELECT COUNT(*) FROM player_match_history WHERE player_id=18527").fetchone()[0] == 0


def test_rollback_preserves_later_edits(incident, tmp_path):
    import repair_player_identity as repair
    receipt = tmp_path / "receipt.json"
    repair.run(incident, apply=True, receipt=receipt)
    with get_connection() as c:
        c.execute("UPDATE players SET current_rank=123 WHERE id=11")
    with pytest.raises(ValueError, match="changed"):
        repair.rollback(incident, receipt)
    with get_connection() as c:
        assert c.execute("SELECT current_rank FROM players WHERE id=11").fetchone()[0] == 123


def test_split_needs_two_entries_in_same_publication(incident):
    import repair_player_identity as repair
    with get_connection() as c:
        r = c.execute("SELECT id,response_json FROM raw_api_responses WHERE endpoint='/rankings'").fetchone()
        c.execute("UPDATE raw_api_responses SET response_json=? WHERE id=?",
                  (json.dumps([x for x in json.loads(r[1]) if x["player_name"] != "Joao Silva"]), r[0]))
    out = repair.run(incident)
    assert [s["parent"] for s in out["splits"]] == [1180]
    assert [s["id"] for s in out["split_held"]] == [471]


def test_duplicate_already_correct_match_counted_once_and_wal_rollback(incident, tmp_path):
    import repair_player_identity as repair
    with get_connection() as c:
        c.execute("PRAGMA journal_mode=WAL")
        old = dict(c.execute("SELECT * FROM player_match_history WHERE won=1 AND match_date='2020-01-01'").fetchone())
        for won in (1, 0):
            row = dict(old, provider_match_id=old["source_match_ref"].replace("winner", "winner" if won else "loser"),
                       player_id=18527 if won else 11, opponent_id=11 if won else 18527, won=won)
            upsert_history_observation(c, row)
    c.close()
    receipt = tmp_path / "wal.json"
    repair.run(incident, apply=True, receipt=receipt)
    with get_connection() as c:
        assert c.execute("SELECT COUNT(*) FROM player_match_history WHERE player_id=18527 AND history_status='ACTIVE'").fetchone()[0] == 1
        assert c.execute("SELECT COUNT(*) FROM player_match_history WHERE player_id=18527 AND history_status='SUPERSEDED'").fetchone()[0] == 1
        assert c.execute("SELECT current_rank FROM players WHERE id=18527").fetchone()[0] == 2
    c.close()
    repair.rollback(incident, receipt)
    with get_connection() as c:
        assert c.execute("SELECT canonical_player_id FROM players WHERE id=18527").fetchone()[0] == 1180


def test_old_rank_requires_unique_source_row_at_exact_date_and_rank(incident):
    import repair_player_identity as repair
    with get_connection() as c:
        source = dict(tourney_date="20200101", winner_rank="47", winner_rank_points="121",
                      winner_name="Stefan Kozlov", loser_rank="52", loser_name="Opposing Player")
        rid = store_raw_response("tennismylife_history", "season.csv", {}, [source], 200, conn=c)
        for day in ("2020-01-01", "2020-01-02"):
            c.execute("INSERT INTO rankings_history(player_id,ranking_date,tour,rank,ranking_points,source_provider,raw_response_id,created_at) "
                      "VALUES (1180,?,'ATP',47,121,'tennismylife_history',?,'old')", (day,rid))
    out = repair.run(incident)
    assert [(r["day"],r["to"]) for r in out["historical_ranks"]] == [("2020-01-01",18527)]
    assert [r["day"] for r in out["historical_rank_held"]] == ["2020-01-02"]


def test_nonterminal_wrong_tour_and_missing_source_are_separate(incident, tmp_path):
    import repair_player_identity as repair
    with get_connection() as c:
        for delta, name in [(0, "Lea Nilsson"), (2, "Unranked Player")]:
            for pid, tour, parent in [(30+delta, "WTA", None), (31+delta, "ATP", 30+delta)]:
                c.execute("INSERT INTO players(id,name,tour,source_provider,created_at,updated_at,canonical_player_id) "
                          "VALUES (?,?,?,'test','old','old',?)", (pid,name,tour,parent))
            c.execute("INSERT INTO player_merge_log(canonical_player_id,canonical_name,duplicate_id,duplicate_name,merged_at) "
                      "VALUES (?,?,?,?, '2026-10-20')", (30+delta,name,31+delta,name))
            c.execute("INSERT INTO player_aliases(alias_norm,canonical_player_id,source) VALUES (?,?,'merge')", (name.lower(),30+delta))
        row = dict(player_id="wta:123", player_name="Lea Nilsson", tour="WTA", rank=1, ranking_date="2026-10-27",
                   raw=dict(source="wta_ranked_players_api",player_id=123,source_ranking_date="2026-10-27"))
        store_raw_response("composite", "/rankings", {}, [row], 200, "ranking", "WTA", conn=c)
    out = repair.run(incident, apply=True, receipt=tmp_path / "tour.json")
    assert [r["player_id"] for r in out["tours"]] == [31]
    assert [r["child"] for r in out["tour_held"]] == [33]
    with get_connection() as c:
        assert [r[0] for r in c.execute("SELECT tour FROM players WHERE id BETWEEN 30 AND 33 ORDER BY id")] == ["WTA","WTA","WTA","ATP"]


def test_only_consistent_season_key_can_correct_a_provider_label(incident, tmp_path):
    import repair_player_identity as repair
    with get_connection() as c:
        for key in ("S0TM", "K0DB"):
            c.execute("INSERT INTO provider_entities(provider_name,entity_type,provider_entity_id,internal_entity_id,entity_name,"
                      "confidence_score,created_at,updated_at) VALUES ('tennismylife_history','player',?,1180,'Different Person',1,'old','old')", (key,))
        for i in range(2):
            rows = [dict(tourney_id=str(i),winner_id="S0TM",winner_name="Toby Samuel",loser_id="K0DB",
                         loser_name="Different Person" if i else "Toby Samuel")]
            store_raw_response("tennismylife_history", "season.csv", {}, rows, 200, "match_history", conn=c)
    out = repair.run(incident, apply=True, receipt=tmp_path/"key.json")
    assert [m["key"] for m in out["mapping_held"]] == ["K0DB"]
    with get_connection() as c:
        assert dict(c.execute("SELECT provider_entity_id,entity_name FROM provider_entities WHERE provider_name='tennismylife_history'")) == {
            "S0TM":"Toby Samuel","K0DB":"Different Person"}


def test_self_match_and_duplicate_perspective_do_not_create_an_extra_elo_win(incident, tmp_path):
    import repair_player_identity as repair
    with get_connection() as c:
        c.execute("INSERT INTO players(id,name,tour,source_provider,created_at,updated_at) "
                  "VALUES (1167,'Toby Samuel','ATP','old','old','old')")
        raw = dict(tourney_id="2020-pair",match_num="1",tourney_date="20200301",round="R32",
                   winner_name="Toby Samuel",loser_name="Stefan Kozlov")
        rid = store_raw_response("tennismylife_history", "season.csv", {}, [raw], 200, conn=c)
        for pid, opp, won in [(1180,1180,1), (1167,1180,1), (1180,1167,0)]:
            ref = "ATP-2020-pair-1-" + ("winner" if won else "loser")
            c.execute("INSERT INTO player_match_history(provider_match_id,player_id,opponent_id,tour,match_date,surface,"
                      "tournament_external_id,tournament_level,round,format,won,source_provider,raw_response_id,created_at) "
                      "VALUES (?,?,?,'ATP','2020-03-01','hard','2020-pair','CHALLENGER','R32','BO3',?,'tennismylife_history',?,'old')",
                      (ref,pid,opp,won,rid))
    repair.run(incident, apply=True, receipt=tmp_path/"pair.json")
    with get_connection() as c:
        assert [tuple(r) for r in c.execute("SELECT player_id,opponent_id,won FROM player_match_history WHERE match_date='2020-03-01' "
                                             "AND history_status='ACTIVE' ORDER BY won")] == [(18527,1167,0),(1167,18527,1)]


def test_missing_history_can_use_the_original_fixture_side_but_not_the_wrong_date(incident):
    import repair_player_identity as repair
    with get_connection() as c:
        for i, date in [(0,"2026-07-25"),(1,"2026-07-24")]:
            event = str(100+i)
            row = dict(id=event, tour="ATP", match_date=date, tournament_id="T", round="R1",
                       player_a_name="Stefan Kozlov", player_b_name="Opposing Player")
            rid = store_raw_response("composite", "/mock/upcoming-matches", {}, [row], 200, conn=c)
            c.execute("INSERT INTO matches(provider_match_id,tour,match_date,tournament_id,player_a_id,player_b_id,round,"
                      "source_provider,raw_response_id,created_at,updated_at) VALUES (?,'ATP','2026-07-25',1,1180,11,'R1','composite',?,'old','old')", (event,rid))
            c.execute("INSERT INTO player_match_history(provider_match_id,player_id,opponent_id,tour,match_date,tournament_external_id,"
                      "tournament_level,round,format,won,source_provider,raw_response_id,created_at) "
                      "VALUES (?,1180,11,'ATP','2026-07-25','T','ATP','R1','BO3',1,'composite',9999,'old')", (event+"-1",))
    out = repair.run(incident)
    rows = {r["ref"]:r for r in out["history"] if r["provider"]=="composite"}
    assert rows["100-1"]["to"] == 18527
    assert "to" not in rows["101-1"]


def test_joao_fixture_keeps_original_version_and_source_time_must_agree(incident, tmp_path):
    import repair_player_identity as repair
    with get_connection() as c:
        for index, source_start in [(1,"2026-05-10T14:00:00Z"),(2,"2026-05-11T14:00:00Z")]:
            raw = dict(event_id=str(index), player_a_name="Joao Silva", player_b_name="Opposing Player", start_time_utc=source_start)
            rid = store_raw_response("sportsbet", "/mock/odds", {"date":"2026-05-11"}, [raw], 200, conn=c)
            c.execute("INSERT INTO matches(provider_match_id,market_event_id,tour,match_date,tournament_id,player_a_id,player_b_id,"
                      "round,source_provider,raw_response_id,created_at,updated_at,start_time_utc) "
                      "VALUES (?,?,'ATP','2026-05-11',1,471,11,'R1','sportsbet',?,'old','old','2026-05-10T14:00:00Z')",
                      (f"sportsbet-{index}",str(index),rid))
    repair.run(incident, apply=True, receipt=tmp_path/"fixture.json")
    with get_connection() as c:
        assert [tuple(r) for r in c.execute("SELECT player_a_id,fixture_status FROM matches ORDER BY id")] == [
            (471,"SUPERSEDED"), (471,"ACTIVE"), (1662,"ACTIVE")]


def test_opponent_change_drops_unattributable_cached_elo(incident, tmp_path):
    import repair_player_identity as repair
    with get_connection() as c:
        # Only winner rows in Elo providers can supply a verifiable prematch rating.
        c.execute("DELETE FROM player_match_history WHERE won=1 AND match_date='2020-01-01'")
        c.execute("UPDATE player_match_history SET opponent_elo=2444 WHERE won=0 AND match_date='2020-01-01'")
    repair.run(incident, apply=True, receipt=tmp_path / "opponent.json")
    with get_connection() as c:
        assert tuple(c.execute("SELECT opponent_id,opponent_elo FROM player_match_history WHERE match_date='2020-01-01'").fetchone()) == (18527,None)


def test_tobys_second_id_requires_matching_source_key_and_counts_repeat_only_once(incident, tmp_path):
    import repair_player_identity as repair
    with get_connection() as c:
        c.execute("INSERT INTO players(id,name,tour,source_provider,created_at,updated_at) "
                  "VALUES (1167,'Toby Samuel','ATP','old','old','old')")
        for n, target, key in [(6,1180,"T1"), (6,1167,"T1"), (7,1167,"T1"), (8,1167,"different")]:
            row = dict(tourney_date=f"2020010{n}",tourney_id=f"2020-T{n}",match_num="1",round="R32",
                       winner_name="Toby Samuel",winner_id=key,loser_name="Opposing Player",loser_id="O1")
            rid = store_raw_response("tennismylife_history","season.csv",{},[row],200,conn=c)
            for won in (1,0):
                upsert_history_observation(c, dict(player_id=target if won else 11,opponent_id=11 if won else target,
                    won=won,provider_match_id=f"ATP-2020-T{n}-1-"+("winner" if won else "loser"),
                    tournament_external_id=f"2020-T{n}",tournament_level="CHALLENGER",round="R32",format="BO3",
                    match_date=f"2020-01-0{n}",surface="hard",tour="ATP",raw_response_id=rid,
                    source_provider="tennismylife_history"))
        c.execute("INSERT INTO provider_entities(provider_name,entity_type,provider_entity_id,internal_entity_id,"
                  "entity_name,confidence_score,created_at,updated_at) VALUES ('legacy','player','actor',1167,'Toby Samuel',1,'old','old')")
    repair.run(incident, apply=True, receipt=tmp_path/"related.json")
    with get_connection() as c:
        assert [tuple(r) for r in c.execute("SELECT match_date,player_id FROM player_match_history WHERE won=1 "
                 "AND match_date>='2020-01-06' AND history_status='ACTIVE' ORDER BY match_date")] == [
                     ("2020-01-06",1180),("2020-01-07",1180),("2020-01-08",1167)]
    assert repair.run(incident)["summary"]["history_moves"] == 0
    from tennis_wc.sources.identity import plan_merges
    from tennis_wc.sources.entity_mapping import get_or_create_player
    with get_connection() as c:
        assert not any({1167,1180} <= {p.canonical_id,*p.duplicate_ids} for p in plan_merges(c))
    from tennis_wc.sources.entity_mapping import PlayerIdentityConflict
    with pytest.raises(PlayerIdentityConflict):
        get_or_create_player("legacy","actor","Toby Samuel","ATP",0)


def test_failed_source_and_contradictory_official_binding_hold_only_their_rows(incident):
    import repair_player_identity as repair
    with get_connection() as c:
        rid = c.execute("SELECT raw_response_id FROM player_match_history WHERE match_date='2020-01-01' LIMIT 1").fetchone()[0]
        c.execute("UPDATE raw_api_responses SET status_code=503 WHERE id=?", (rid,))
        c.execute("INSERT INTO provider_entities(provider_name,entity_type,provider_entity_id,internal_entity_id,entity_name,"
                  "confidence_score,created_at,updated_at) VALUES ('composite','player','atp_pdf:joao-silva',11,'Opposing Player',1,'old','old')")
    plan = repair.run(incident)
    assert [s["parent"] for s in plan["splits"]] == [1180]
    assert [s["id"] for s in plan["split_held"]] == [471]
    assert all("to" not in h for h in plan["history"] if h["day"] == "2020-01-01")


def test_cli_backup_receipt_and_rollback_cover_all_tables(incident, tmp_path, monkeypatch, capsys):
    from contextlib import closing
    import repair_player_identity as repair

    receipt = tmp_path / "cli.json"
    dry = tmp_path / "dry.json"
    def cli(*options):
        monkeypatch.setattr(sys, "argv", ["repair_player_identity.py","--db",str(incident),*options])
        repair.main()
        capsys.readouterr()
    with closing(repair.connect(incident,"ro")) as db:
        before = repair.fingerprint(db)
    cli("--receipt",str(dry))
    with closing(repair.connect(incident,"ro")) as db:
        assert repair.fingerprint(db) == before
    cli("--apply","--receipt",str(receipt))
    record = json.loads(receipt.read_text())
    assert record["backup_sha256"] == repair.file_hash(Path(record["backup"]))
    assert record["rebuilt"]["elo_history_rows"] and record["rebuilt"]["elo_history_v2_rows"]
    cli("--rollback",str(receipt))
    with closing(repair.connect(incident,"ro")) as db:
        assert repair.fingerprint(db) == before


@pytest.mark.parametrize("source_ok", [True,False])
def test_atp_tour_correction_requires_the_captured_pdf(incident,tmp_path,source_ok):
    import repair_player_identity as repair
    with get_connection() as c:
        pid = c.execute("INSERT INTO players(name,tour,source_provider,created_at,updated_at) "
                        "VALUES ('Diego Dedura','WTA','legacy','old','old')").lastrowid
        rid, stored = c.execute("SELECT id,response_json FROM raw_api_responses WHERE endpoint='/rankings'").fetchone()
        rows = json.loads(stored)
        rows.append(dict(rows[0], player_id="atp_pdf:diego-dedura", player_name="Diego Dedura", rank=181))
        c.execute("UPDATE raw_api_responses SET response_json=? WHERE id=?",(json.dumps(rows),rid))
        if not source_ok:
            c.execute("UPDATE raw_api_responses SET response_json='{}' WHERE endpoint='/rankings/source-evidence'")
    repair.run(incident,apply=True,receipt=tmp_path/"atp.json")
    with get_connection() as c:
        assert tuple(c.execute("SELECT tour,current_rank FROM players WHERE id=?",(pid,)).fetchone()) == (
            ("ATP",181) if source_ok else ("WTA",None))
