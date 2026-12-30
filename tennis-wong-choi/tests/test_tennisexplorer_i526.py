"""I526：單打場次唔准配雙打賽果（draw_kind 最源頭排除）；撞期兩日都夾就唔揀。"""
from __future__ import annotations

import json

import pytest

PAGE = "2026-08-06"   # 中歐日子
SINGLES_WIN = ((6, 0), (6, 1))           # 單打：Glushkova 2-0
DOUBLES_LOSS = ((3, 6), (2, 6))          # 同名雙打：Glushkova 方 0-2


def _result(draw_kind="SINGLES", sets=SINGLES_WIN, a="Glushkova D.", b="Jovanovic M."):
    from tennis_wc.sources.providers.tennisexplorer_provider import ParsedResult

    a_sets = sum(x > y for x, y in sets)
    return ParsedResult(tournament_name="ITF W15 Somewhere", player_a_name=a, player_b_name=b,
                        player_a_sets=a_sets, player_b_sets=len(sets) - a_sets, draw_kind=draw_kind,
                        sets=[{"player_a_games": x, "player_b_games": y} for x, y in sets])


@pytest.fixture
def db(tmp_path, monkeypatch):
    from conftest import configure_test_db

    configure_test_db(tmp_path, monkeypatch)
    from tennis_wc.store.migrations import init_db
    from tennis_wc.store.db import get_connection

    init_db()
    conn = get_connection()
    for pid, name in ((1, "Denislava Glushkova"), (2, "Mirjana Jovanovic"),
                      (3, "Glushkova D./Petrova A."), (4, "Jovanovic M./Ivanova B.")):
        conn.execute("INSERT INTO players (id, name, tour, source_provider, created_at, updated_at) "
                     "VALUES (?,?,?,?,?,?)", (pid, name, "WTA", "test", "now", "now"))
    conn.commit()
    return conn


def _fixture(conn, mid, day, start, a=1, b=2):
    conn.execute(
        """INSERT INTO matches (id, provider_match_id, tour, match_date, tournament_id, player_a_id,
               player_b_id, round, source_provider, created_at, updated_at, start_time_utc)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
        (mid, f"M{mid}", "WTA", day, 1, a, b, "R1", "sportsbet", "now", "now", start))
    conn.commit()


def _ingest(results, page=PAGE):
    from tennis_wc.sources import ingest_tennisexplorer

    class _Stub:
        def fetch_results_for_date(self, match_date):
            return (list(results), 0) if match_date == page else ([], 0)

    return ingest_tennisexplorer.ingest_tennisexplorer_results(page, provider=_Stub())


def _stored(conn, mid=1):
    row = conn.execute("SELECT winner_player_id, score_json FROM match_results "
                       "WHERE match_id=? AND source_provider='tennisexplorer'", (mid,)).fetchone()
    return None if row is None else (row["winner_player_id"], json.loads(row["score_json"]))


def _games(conn, mid=1):
    return [(s["player_a_games"], s["player_b_games"]) for s in _stored(conn, mid)[1]["sets"]]


@pytest.mark.parametrize("order", ["singles_first", "doubles_first"])
@pytest.mark.parametrize("same_page", [True, False])
def test_singles_fixture_ends_with_singles_result_in_either_order(db, order, same_page):
    _fixture(db, 1, PAGE, "2026-08-06T08:00:00Z")
    rows = [_result("SINGLES", SINGLES_WIN), _result("DOUBLES", DOUBLES_LOSS)]
    if order == "doubles_first":
        rows.reverse()
    outs = [_ingest(rows)] if same_page else [_ingest([r]) for r in rows]
    assert sum(o["imported"] for o in outs) == 1 and sum(o["unmatched"] for o in outs) == 1
    assert _stored(db)[0] == 1 and _games(db) == list(SINGLES_WIN)


def test_doubles_result_goes_to_doubles_fixture_only(db):
    _fixture(db, 1, PAGE, "2026-08-06T08:00:00Z")
    _fixture(db, 2, PAGE, "2026-08-06T09:00:00Z", a=3, b=4)
    out = _ingest([_result("SINGLES", SINGLES_WIN),
                   _result("DOUBLES", DOUBLES_LOSS, a="Glushkova D./Petrova A.",
                           b="Jovanovic M./Ivanova B.")])
    assert out["imported"] == 2
    assert _games(db, 1) == list(SINGLES_WIN) and _games(db, 2) == list(DOUBLES_LOSS)


def test_contradicting_kind_is_never_matched(db):
    _fixture(db, 1, PAGE, "2026-08-06T08:00:00Z", a=3, b=4)   # 雙打場次
    out = _ingest([_result("SINGLES", a="Glushkova D./Petrova A.", b="Jovanovic M./Ivanova B.")])
    assert out["imported"] == 0 and out["unmatched"] == 1 and _stored(db) is None


@pytest.mark.parametrize("kind", [None, "", "MIXED"])
def test_unknown_draw_kind_keeps_old_behaviour(db, kind):
    _fixture(db, 1, PAGE, "2026-08-06T08:00:00Z")
    out = _ingest([_result(kind, SINGLES_WIN)])
    assert out["imported"] == 1 and out["warnings"] == [] and _games(db) == list(SINGLES_WIN)
    # 不明 = 照舊：後到嘅照樣覆寫（origin/main 行為）
    _ingest([_result(kind, DOUBLES_LOSS)])
    assert _games(db) == list(DOUBLES_LOSS)


def test_later_singles_correction_still_overwrites(db):
    _fixture(db, 1, PAGE, "2026-08-06T08:00:00Z")
    _ingest([_result("SINGLES", SINGLES_WIN)])
    fixed = ((6, 0), (4, 6), (6, 1))
    out = _ingest([_result("SINGLES", fixed)])
    assert out["imported"] == 1 and _games(db) == list(fixed)


def test_clash_yesterday_and_today_both_fit_is_left_for_later(db):
    _fixture(db, 1, "2026-08-05", "2026-08-05T02:00:00Z")   # 較早場次：可能改期到今日
    _fixture(db, 2, PAGE, "2026-08-06T08:00:00Z")
    out = _ingest([_result("SINGLES")])
    assert out["ambiguous"] == 1 and out["imported"] == 0
    assert len(out["warnings"]) == 1 and "留待下次" in out["warnings"][0]
    assert db.execute("SELECT COUNT(*) FROM match_results").fetchone()[0] == 0


def test_clash_ignores_score_gap(db, monkeypatch):
    from tennis_wc.sources import ingest_tennisexplorer as te

    _fixture(db, 1, "2026-08-05", "2026-08-05T02:00:00Z")
    _fixture(db, 2, PAGE, "2026-08-06T08:00:00Z")
    # 今日場次 2.0、較早場次啱啱過門檻：分差大都唔揀
    monkeypatch.setattr(te, "_pair_score",
                        lambda r, f: (2.0 if f["id"] == 2 else te.MIN_PAIR_SCORE, "direct"))
    out = _ingest([_result("SINGLES")])
    assert out["ambiguous"] == 1 and out["imported"] == 0


def test_no_clash_when_earlier_fixture_is_other_kind(db):
    _fixture(db, 1, "2026-08-05", "2026-08-05T02:00:00Z", a=3, b=4)   # 較早嗰場係雙打
    _fixture(db, 2, PAGE, "2026-08-06T08:00:00Z")
    out = _ingest([_result(None)])   # draw_kind 不明：靠場次類型分
    assert out["imported"] == 1 and out["ambiguous"] == 0 and _stored(db, 2) is not None


def test_rerun_at_two_times_gives_same_result(db, monkeypatch):
    from tennis_wc.sources import ingest_tennisexplorer as te

    _fixture(db, 1, PAGE, "2026-08-06T08:00:00Z")
    rows = [_result("DOUBLES", DOUBLES_LOSS), _result("SINGLES", SINGLES_WIN)]
    seen = []
    for now in ("2026-08-07T01:00:00Z", "2026-08-09T13:30:00Z"):
        monkeypatch.setattr(te, "utc_now", lambda now=now: now)
        out = _ingest(rows)
        seen.append(({k: out[k] for k in ("imported", "unmatched", "ambiguous")}, _stored(db)))
    assert seen[0] == seen[1] and seen[0][1][0] == 1
