"""補收漏賽：身份只靠兩邊賽程佐證，兩邊都確認先寫，預設唔准寫正式庫。"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import repair_te_history as rep  # noqa: E402
from test_tennisexplorer_history import _result, _setup  # noqa: E402

DAY = "2026-12-01"
NOW = "2026-12-01T00:00:00Z"


def _player(conn, pid, name, tour="ATP"):
    conn.execute("INSERT INTO players (id, name, tour, source_provider, created_at, updated_at) VALUES (?,?,?,'t',?,?)",
                 (pid, name, tour, NOW, NOW))


def _fixture(conn, a, b, day=DAY):
    conn.execute("PRAGMA foreign_keys=OFF")
    conn.execute("INSERT INTO matches (provider_match_id, tour, match_date, tournament_id, round, player_a_id, player_b_id, source_provider, created_at, updated_at) "
                 "VALUES (?, 'WTA', ?, 1, 'R', ?, ?, 't', ?, ?)", (f"{day}-{a}-{b}", day, a, b, NOW, NOW))


def _run(conn, monkeypatch, results, day=DAY):
    monkeypatch.setattr(rep, "load_pages", lambda *_: ({day: (1, results)}, {}))
    conn.execute("INSERT OR IGNORE INTO raw_api_responses (id, provider_name, endpoint, request_url_hash, request_params_json, "
                 "response_json, status_code, fetched_at, entity_type, created_at) VALUES (1,'t','t','h','{}','{}',200,?,'x',?)", (NOW, NOW))
    return rep.repair(conn, day, day)


def _history(conn):
    return [tuple(r) for r in conn.execute("SELECT player_id, opponent_id, won FROM player_match_history ORDER BY won DESC")]


def test_mislabelled_players_are_recovered_from_the_fixture(tmp_path, monkeypatch):
    conn = _setup(tmp_path, monkeypatch)
    _player(conn, 1, "Lucia Bronzetti")          # 錯標 ATP
    _player(conn, 2, "Sofia Avataneo", "UNKNOWN")
    _player(conn, 3, "Bronzetti L.")             # 縮寫分身：唔可以寫落佢度
    _fixture(conn, 1, 2)
    out = _run(conn, monkeypatch, [_result("ITF W35 Rome", "Bronzetti L.", "Avataneo S.")])
    assert out["stats"]["added_matches"] == 1
    assert _history(conn) == [(1, 2, 1), (2, 1, 0)]
    assert conn.execute("SELECT tour FROM players WHERE id=1").fetchone()[0] == "ATP", "標籤唔郁"
    again = _run(conn, monkeypatch, [_result("ITF W35 Rome", "Bronzetti L.", "Avataneo S.")])
    assert "added_matches" not in again["stats"] and len(_history(conn)) == 2


def test_name_alone_or_one_side_is_not_enough(tmp_path, monkeypatch):
    conn = _setup(tmp_path, monkeypatch)
    _player(conn, 1, "Lucia Bronzetti")
    _player(conn, 2, "Sofia Avataneo")
    _player(conn, 4, "Maria Rossi")
    _fixture(conn, 1, 4)
    out = _run(conn, monkeypatch, [_result("ITF W35 Rome", "Bronzetti L.", "Avataneo S.")])
    assert out["identities"] == {} and _history(conn) == []


def test_two_people_with_the_same_initial_are_held(tmp_path, monkeypatch):
    conn = _setup(tmp_path, monkeypatch)
    _player(conn, 1, "Lucia Bronzetti")
    _player(conn, 2, "Sofia Avataneo")
    _player(conn, 5, "Laura Bronzetti")
    _fixture(conn, 1, 2)
    _fixture(conn, 5, 2)
    out = _run(conn, monkeypatch, [_result("ITF W35 Rome", "Bronzetti L.", "Avataneo S.")])
    assert out["identity_held"] == {"ref_matches_several_players": 1} and _history(conn) == []


def test_ref_on_both_tours_and_ranking_conflict_are_held(tmp_path, monkeypatch):
    conn = _setup(tmp_path, monkeypatch)
    _player(conn, 1, "Lucia Bronzetti")
    _player(conn, 2, "Sofia Avataneo")
    _fixture(conn, 1, 2)
    monkeypatch.setattr(rep.identity, "ranking_tour", lambda _c, pid: "ATP" if pid == 1 else None)
    out = _run(conn, monkeypatch, [_result("ITF W35 Rome", "Bronzetti L.", "Avataneo S.")])
    assert out["identity_held"] == {"ranking_tour_conflict": 1} and _history(conn) == []
    women, men = _result("ITF W35 Rome", "Bronzetti L.", "Avataneo S."), _result("Rome challenger", "Bronzetti L.", "Avataneo S.")
    assert _run(conn, monkeypatch, [women, men])["identity_held"] == {"ref_on_both_tours": 2}


def test_a_match_another_source_already_has_is_not_duplicated(tmp_path, monkeypatch):
    conn = _setup(tmp_path, monkeypatch)
    _player(conn, 1, "Lucia Bronzetti")
    _player(conn, 2, "Sofia Avataneo")
    _fixture(conn, 1, 2)
    monkeypatch.setattr(rep, "already_known", lambda *_: True)
    assert _run(conn, monkeypatch, [_result("ITF W35 Rome", "Bronzetti L.", "Avataneo S.")])["stats"]["WTA_known_elsewhere"] == 1
    assert _history(conn) == []


def test_conflicting_winner_retirement_and_disputed_fixture_are_held(tmp_path, monkeypatch):
    from dataclasses import replace

    conn = _setup(tmp_path, monkeypatch)
    _player(conn, 1, "Lucia Bronzetti")
    _player(conn, 2, "Sofia Avataneo")
    _fixture(conn, 1, 2)
    won = _result("ITF W35 Rome", "Bronzetti L.", "Avataneo S.")
    lost = replace(won, player_a_sets=0, player_b_sets=2)
    assert rep.conflicting_refs({"d1": (1, [won]), "d2": (2, [won])}) == set()
    assert rep.conflicting_refs({"d1": (1, [won]), "d2": (2, [lost])}) == {won.match_source_ref}
    assert _run(conn, monkeypatch, [won, lost])["stats"]["WTA_source_conflict"] == 2
    assert _run(conn, monkeypatch, [replace(won, retired=True)])["stats"]["WTA_retired_held"] == 1
    conn.execute("UPDATE matches SET fixture_status='DISPUTED'")
    assert _run(conn, monkeypatch, [won])["identities"] == {}
    assert _history(conn) == []


def test_disputed_fixture_is_held_even_when_other_days_confirm_both_players(tmp_path, monkeypatch):
    conn = _setup(tmp_path, monkeypatch)
    for pid, name in ((1, "Lucia Bronzetti"), (2, "Sofia Avataneo")):
        _player(conn, pid, name)
    won, early = _result("ITF W35 Rome", "Bronzetti L.", "Avataneo S."), "2026-11-10"
    _fixture(conn, 1, 2, early)
    _fixture(conn, 1, 2)
    conn.execute("UPDATE matches SET fixture_status='DISPUTED' WHERE match_date=?", (DAY,))
    chosen, _ = rep.resolve_identities(conn, {early: (1, [won])}, *rep.fixtures_by_day(conn, early, DAY))
    monkeypatch.setattr(rep, "resolve_identities", lambda *_: (chosen, {}))
    assert _run(conn, monkeypatch, [won])["stats"]["WTA_disputed_fixture"] == 1
    assert _history(conn) == []
    conn.execute("UPDATE matches SET fixture_status='NOT_LISTED' WHERE match_date=?", (DAY,))     # 只係冇再列出，唔係有爭議
    assert _run(conn, monkeypatch, [won])["stats"]["added_matches"] == 1


def test_unexpected_count_rolls_everything_back(tmp_path, monkeypatch):
    conn = _setup(tmp_path, monkeypatch)
    _player(conn, 1, "Lucia Bronzetti")
    _player(conn, 2, "Sofia Avataneo")
    _fixture(conn, 1, 2)
    _run(conn, monkeypatch, [])
    conn.commit()
    path = conn.execute("PRAGMA database_list").fetchone()[2]
    monkeypatch.setattr(rep, "load_pages", lambda *_: ({DAY: (1, [_result("ITF W35 Rome", "Bronzetti L.", "Avataneo S.")])}, {}))
    args = ["--db", path, "--since", DAY, "--until", DAY, "--apply", "--expect-added"]
    with pytest.raises(RuntimeError, match="已還原"):
        rep.main([*args, "2"])
    assert _history(conn) == []
    assert rep.main([*args, "1"]) == 0 and len(_history(conn)) == 2


def test_production_database_is_refused_by_default(tmp_path, monkeypatch):
    db = tmp_path / "live.db"
    db.write_bytes(b"")
    monkeypatch.setattr(rep, "PRODUCTION", db)
    with pytest.raises(SystemExit):
        rep.main(["--db", str(db), "--apply"])
    assert db.read_bytes() == b""
