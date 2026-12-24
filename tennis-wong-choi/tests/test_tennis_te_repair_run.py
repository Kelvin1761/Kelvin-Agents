"""D6 執行工具：備份、補收、由頭重建、核對；任何一步唔啱都要成個交易回滾。"""
from __future__ import annotations

from dataclasses import replace
import fcntl
import json
from pathlib import Path
import sqlite3
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import tennis_te_repair_run as job  # noqa: E402
from test_repair_te_history import DAY, NOW, _fixture, _player  # noqa: E402
from test_tennisexplorer_history import _result, _setup  # noqa: E402


def _seed_old_rows(conn):
    """正式庫本身有舊往績、舊觀察同舊預測：成功失敗都唔准郁。"""
    for won, a, b in ((1, 1, 2), (0, 2, 1)):
        conn.execute("INSERT INTO player_match_history (provider_match_id, player_id, opponent_id, tour, match_date, tournament_external_id, "
                     "tournament_level, round, format, won, source_provider, raw_response_id, created_at, canonical_event_key) "
                     "VALUES (?,?,?,'WTA','2020-01-01','t','l','r','f',?,'manual',1,?,'old')", (f"old-{won}", a, b, won, NOW))
    conn.execute("INSERT INTO history_observations (history_id, observation_kind, observed_at, raw_response_id, payload_json) VALUES (1,'x',?,1,'{}')", (NOW,))
    conn.commit()


@pytest.fixture
def ready(tmp_path, monkeypatch):
    conn = _setup(tmp_path, monkeypatch)
    _player(conn, 1, "Lucia Bronzetti")
    _player(conn, 2, "Sofia Avataneo")
    _fixture(conn, 1, 2)
    conn.execute("INSERT INTO raw_api_responses (id, provider_name, endpoint, request_url_hash, request_params_json, "
                 "response_json, status_code, fetched_at, entity_type, created_at) VALUES (1,'t','t','h','{}','{}',200,?,'x',?)", (NOW, NOW))
    from tennis_wc.model import elo_history, match
    monkeypatch.setattr(match, "ELO_V2_SINCE", "9999-12-31")
    elo_history.ensure_schema(conn)
    elo_history.record(conn, [(1, "2020-01-01", "", 1999.0, 9)])          # 舊重建留低嘅過期評分
    elo_history.replace_post_match(conn, [(1, "2020-01-01", "", 1998.0, 9)])
    conn.commit()
    _seed_old_rows(conn)
    db = Path(conn.execute("PRAGMA database_list").fetchone()[2])
    monkeypatch.setattr(job.vac, "mounted", lambda _p: True)
    monkeypatch.setattr(job.repair, "load_pages", lambda *_: ({DAY: (1, [_result("ITF W35 Rome", "Bronzetti L.", "Avataneo S.")])}, {}))
    return db, lambda expected=1, **kw: job.run(db, tmp_path / "backup", tmp_path / "logs", expected, DAY, DAY, **kw)


def _dump(db):
    with sqlite3.connect(db) as conn:
        return {t: conn.execute(f'SELECT * FROM "{t}"').fetchall()
                for t, in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}


def test_success_rebuilds_both_versions_without_leftovers(ready):
    db, go = ready
    out = go()
    assert out["status"] == "ok" and all(out["checks"].values())
    after = _dump(db)
    assert len(after["player_match_history"]) == 4
    for table in ("player_elo_history", "player_elo_history_v2"):
        assert {row[1] for row in after[table]} == {DAY}                      # 過期評分清走
    listed = Path(out["backup"]).with_suffix(".matches.json")
    listed = json.loads(listed.read_text())
    assert [m[0] for m in listed["rows"]] == [DAY, DAY] and "match-detail" in listed["refs"][0][1]
    with sqlite3.connect(out["backup"]) as conn:                              # 備份＝郁之前
        assert conn.execute("SELECT COUNT(*) FROM player_match_history").fetchone()[0] == 2


def test_two_matches_on_one_day_still_verify(ready, monkeypatch):
    db, go = ready
    with sqlite3.connect(db) as conn:
        _player(conn, 3, "Anna Danilina")
        _fixture(conn, 1, 3)
    rows = [_result("ITF W35 Rome", "Bronzetti L.", "Avataneo S."), _result("ITF W35 Rome", "Bronzetti L.", "Danilina A.")]
    rows[1] = replace(rows[1], match_source_ref=rows[1].match_source_ref[:-1] + "2")
    monkeypatch.setattr(job.repair, "load_pages", lambda *_: ({DAY: (1, rows)}, {}))
    out = go(2)
    with sqlite3.connect(db) as conn:                                         # 同一日只留最後一個評分
        assert conn.execute("SELECT COUNT(*) FROM player_elo_history_v2").fetchone()[0] < out["built"]["elo_history_v2_rows"]


@pytest.mark.parametrize("broken", ["count", "list", "rebuild", "v2", "verify", "interrupt", "swapped", "report"])
def test_any_failure_rolls_everything_back(ready, monkeypatch, tmp_path, broken):
    db, go = ready
    before, kw = _dump(db), {}

    def boom(*_a, **_k):
        raise KeyboardInterrupt if broken == "interrupt" else ValueError("boom")
    if broken == "list":
        kw["expect_list"] = tmp_path / "list.json"
        kw["expect_list"].write_text(json.dumps({"rows": [[DAY, "其他場", "x", 1, 1, 2, w] for w in (0, 1)], "refs": [[DAY, "x", 1, 2]]}))
    elif broken == "rebuild":
        monkeypatch.setattr("tennis_wc.model.elo_history.record", boom)
    elif broken == "v2":
        monkeypatch.setattr("tennis_wc.model.elo_history.replace_post_match", boom)
    elif broken in ("verify", "interrupt"):
        monkeypatch.setattr(job, "verify", boom)
    elif broken == "swapped":
        real = job.repair.repair

        def wrong(conn, *a):
            out = real(conn, *a)
            conn.execute("UPDATE player_match_history SET opponent_id=player_id WHERE won=0")
            return out
        monkeypatch.setattr(job.repair, "repair", wrong)
    elif broken == "report":
        real_write = Path.write_text
        monkeypatch.setattr(Path, "write_text", lambda self, *a, **k: boom() if self.name.endswith(".matches.json") else real_write(self, *a, **k))
    expected = {"count": "補回 1 場", "list": "逐場清單", "swapped": "互為對手", "interrupt": None}.get(broken, "boom")
    with pytest.raises((RuntimeError, ValueError, KeyboardInterrupt), match=expected):
        go(2 if broken == "count" else 1, **kw)
    assert _dump(db) == before
    saved, = (p for p in (tmp_path / "backup").glob("*.json") if "." not in p.stem)
    assert json.loads(saved.read_text())["status"] == "failed"


def test_nobody_else_can_write_until_commit(ready, monkeypatch):
    db, go = ready
    real, seen = job.verify, []

    def outsider(conn, *args):
        with sqlite3.connect(db, timeout=0) as other:
            assert other.execute("SELECT COUNT(*) FROM player_match_history").fetchone()[0] == 2   # 仲睇到舊嘢
            with pytest.raises(sqlite3.OperationalError, match="locked"):
                other.execute("UPDATE matches SET round='R2'")
            seen.append(1)
        return real(conn, *args)
    monkeypatch.setattr(job, "verify", outsider)
    assert go()["status"] == "ok" and seen


def test_v2_failure_is_raised_directly_not_swallowed(ready, monkeypatch):
    from tennis_wc.model import elo_history, match
    db, go = ready
    before = _dump(db)
    monkeypatch.setattr(match, "ELO_VERSION", "v2")

    def half(conn, _rows):
        conn.execute("DELETE FROM player_elo_history_v2")
        raise LookupError("v2 half way")
    monkeypatch.setattr(elo_history, "replace_post_match", half)
    monkeypatch.setattr(job, "verify", lambda *_: pytest.fail("唔應該去到核對"))
    with pytest.raises(LookupError, match="v2 half way"):
        go()
    assert _dump(db) == before


@pytest.mark.parametrize("sql", ["UPDATE matches SET round='R2'", "UPDATE players SET name='X' WHERE id=2", "DELETE FROM players",
                                 "ALTER TABLE matches ADD COLUMN wrong TEXT",
                                 "INSERT OR REPLACE INTO raw_api_responses SELECT id,'x',endpoint,request_url_hash,request_params_json,'{}',status_code,"
                                 "fetched_at,entity_type,entity_external_id,created_at FROM raw_api_responses LIMIT 1",
                                 "UPDATE history_observations SET payload_json=json_set(payload_json,'$.opponent_id',99) WHERE id=(SELECT MAX(id) FROM history_observations)",
                                 "INSERT INTO history_observations (history_id,observation_kind,observed_at,raw_response_id,payload_json) VALUES (1,'SUPERSEDED','x',1,'{}')",
                                 "UPDATE player_match_history SET round='R2' WHERE provider_match_id='old-1'"])
def test_unexpected_change_to_old_data_is_refused(ready, monkeypatch, sql):
    db, go = ready
    before, real = _dump(db), job.verify

    def sneaky(conn, *args):
        conn.execute(sql)
        return real(conn, *args)
    monkeypatch.setattr(job, "verify", sneaky)
    with pytest.raises((RuntimeError, sqlite3.Error), match="舊往績|觀察紀錄|唔准覆寫|append-only|not authorized|prohibited"):
        go()
    assert _dump(db) == before


def test_second_pass_damage_is_caught(ready, monkeypatch):
    db, go = ready
    before, real, calls = _dump(db), job.repair.repair, []

    def second_breaks(conn, *a):
        out = real(conn, *a)
        calls.append(1)
        if len(calls) == 2:
            conn.execute("UPDATE player_match_history SET source_match_ref='wrong' WHERE won=0 AND provider_match_id NOT LIKE 'old%'")
        return out
    monkeypatch.setattr(job.repair, "repair", second_breaks)
    with pytest.raises(RuntimeError, match="互為對手"):
        go()
    assert _dump(db) == before


def test_long_reader_blocks_commit_and_everything_rolls_back(ready, monkeypatch):
    db, go = ready
    before, real = _dump(db), job.verify
    monkeypatch.setattr(job, "BUSY_SECONDS", 0.1)
    reader = sqlite3.connect(db, isolation_level=None)

    def slow_reader(conn, *args):
        reader.execute("BEGIN")
        reader.execute("SELECT COUNT(*) FROM matches").fetchone()
        return real(conn, *args)
    monkeypatch.setattr(job, "verify", slow_reader)
    with pytest.raises(sqlite3.OperationalError, match="locked"):
        go()
    reader.close()
    assert _dump(db) == before


def test_run_after_the_monitor_started_is_refused(ready, monkeypatch):
    from tennis_wc.model import match
    db, go = ready
    before = _dump(db)
    monkeypatch.setattr(match, "ELO_V2_SINCE", DAY)
    with pytest.raises(RuntimeError, match="已經開始計"):
        go()
    assert _dump(db) == before


def test_busy_lock_and_production_without_list_stop_before_anything(ready, tmp_path, monkeypatch):
    db, go = ready
    before = _dump(db)
    (tmp_path / "logs").mkdir()
    with (tmp_path / "logs" / job.vac.LOCKS[0]).open("w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        with pytest.raises(RuntimeError, match="網球工作行緊"):
            go()
    monkeypatch.setattr(job.repair, "PRODUCTION", db)
    with pytest.raises(RuntimeError, match="--expect-list"):
        go()
    assert _dump(db) == before and not (tmp_path / "backup").exists()
    bad = tmp_path / "null.json"
    bad.write_text("null")
    with pytest.raises(RuntimeError, match="格式"):
        go(expect_list=bad)
