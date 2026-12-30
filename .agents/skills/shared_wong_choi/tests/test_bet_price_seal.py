"""I429／K244：落注價封存（四旺財共用）同落注價對收市價（唯讀紙上診斷）。"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[2]))

from shared_wong_choi import bet_price_seal as S  # noqa: E402
from shared_wong_choi import closing_value as C  # noqa: E402

DAY = "2026-12-29"


def _bet(bet_id="b1", **extra):
    bet = {"bet_id": bet_id, "price": 2.1, "source": "sportsbet", "quoted_at": "2026-12-29T09:00:00+00:00",
           "start": "2026-12-29T10:00:00+00:00", "line": 24.5, "side": "over",
           "model_version": "v3", "prob": 0.55, "candidates": [{"x": 1}],
           "second_quote": {"source": "ladbrokes", "price": 2.05, "quoted_at": "2026-12-29T08:58:00Z", "line": 24.5}}
    bet.update(extra)
    return bet


# ---------------------------------------------------------------- 封存

def test_seal_writes_once_and_never_overwrites(tmp_path):
    first = S.seal("nba", DAY, [_bet()], sealed_at="2026-12-29T09:01:00+00:00", root=tmp_path)
    again = S.seal("nba", DAY, [_bet(price=3.0)], sealed_at="2026-12-29T09:30:00+00:00", root=tmp_path)
    assert (first["written"], again["written"], again["kept"]) == (1, 0, 1)
    seals, notes = S.load("nba", DAY, root=tmp_path)
    assert seals["b1"]["price"] == 2.1 and seals["b1"]["sealed_at"].startswith("2026-12-29T09:01")
    assert seals["b1"]["second_quote"]["source"] == "ladbrokes" and seals["b1"]["candidates"] == [{"x": 1}]
    assert notes == []


@pytest.mark.parametrize("bad", [
    {"source": ""},                                   # 冇來源
    {"quoted_at": "2026-12-29T09:00:00"},             # 冇時區
    {"price": 1.0},                                   # 唔係有效價
    {"model_version": ""},                            # 冇模型版本
    {"second_quote": {"missing": " "}},               # 冇第二莊又冇寫原因
    {"second_quote": None},
    {"candidates": None},
    {"prob": 1.5},
])
def test_seal_rejects_whole_batch_on_bad_row(tmp_path, bad):
    with pytest.raises(ValueError):
        S.seal("tennis", DAY, [_bet("ok"), _bet("bad", **bad)], root=tmp_path)
    assert S.load("tennis", DAY, root=tmp_path) == ({}, [])


def test_missing_second_quote_with_reason_is_accepted(tmp_path):
    S.seal("au", DAY, [_bet(second_quote={"missing": "冇第二莊"})], root=tmp_path)
    assert S.load("au", DAY, root=tmp_path)[0]["b1"]["second_quote"] == {"missing": "冇第二莊"}


def test_note_requires_reason_and_known_kind(tmp_path):
    S.note("nba", DAY, "b1", "withdrawn", "收咗盤", at="2026-12-29T09:40:00+00:00", root=tmp_path)
    assert S.load("nba", DAY, root=tmp_path)[1][0]["reason"] == "收咗盤"
    with pytest.raises(ValueError):
        S.note("nba", DAY, "b1", "line_moved", "", root=tmp_path)
    with pytest.raises(ValueError):
        S.note("nba", DAY, "b1", "voided", "x", root=tmp_path)


def test_unknown_domain_and_bad_day_rejected(tmp_path):
    with pytest.raises(ValueError):
        S.seal("golf", DAY, [_bet()], root=tmp_path)
    with pytest.raises(ValueError):
        S.seal("nba", "29-12-2026", [_bet()], root=tmp_path)


def test_default_root_under_pytest_is_not_real_data_root(monkeypatch):
    monkeypatch.delenv("WC_BET_PRICE_SEAL_ROOT", raising=False)
    assert "WongChoiData" not in str(S.seal_root())


# ---------------------------------------------------------------- 對收市價

SEAL = {"price": 2.1, "quoted_at": "2026-12-29T09:00:00+00:00", "sealed_at": "2026-12-29T09:00:00+00:00",
        "start": "2026-12-29T10:00:00+00:00", "line": 24.5, "side": "over"}
SEALED = "2026-12-29T09:01:00Z"      # evaluate 測試用嘅出單時間（唔寫就係今日真時間，晚過所有報價）


def _q(at, price, other=None, line=24.5):
    return {"quoted_at": f"2026-12-29T{at}:00+00:00", "line": line, "price": price, "other": other}


def test_compare_ok_uses_last_pre_start_same_line_quote():
    out = C.compare(SEAL, [_q("09:30", 2.0, 1.85), _q("09:55", 1.9, 1.95), _q("10:05", 1.5, 2.6)])
    assert out["status"] == "ok" and out["close_price"] == 1.9 and out["minutes_before_start"] == 5.0
    assert out["clv_pct"] == pytest.approx(2.1 / 1.9 - 1)
    fair = (1 / 1.9) / (1 / 1.9 + 1 / 1.95)
    assert out["clv_fair"] == pytest.approx(2.1 * fair - 1)


def test_compare_too_wide():
    out = C.compare(SEAL, [_q("09:55", 1.5, 1.5)])            # 水位 33%
    assert out["status"] == "too_wide" and "clv_fair" not in out


def test_compare_after_start_only():
    assert C.compare(SEAL, [_q("10:00", 1.9, 1.9), _q("10:20", 1.8, 2.0)])["status"] == "after_start"


def test_compare_unmatched_reasons():
    assert C.compare(SEAL, [_q("08:00", 1.9, 1.9)])["reason"] == "出單後冇再有報價"
    assert C.compare(SEAL, [_q("09:30", 1.9, 1.9, line=25.5)])["reason"] == "出單後只有其他線（改咗線）"
    assert C.compare({**SEAL, "start": None}, [_q("09:30", 1.9, 1.9)])["status"] == "unmatched"


def test_compare_cutoff_is_actual_bet_time_not_quote_time():
    """09:00 原價、09:05 出單、09:02 報價唔係收市價（舊版用 quoted_at 篩，會當 09:02 係收市 → ok）。"""
    seal = {**SEAL, "sealed_at": "2026-12-29T09:05:00+00:00"}
    assert C.compare(seal, [_q("09:02", 1.7, 2.2)])["reason"] == "出單後冇再有報價"
    out = C.compare(seal, [_q("09:02", 1.7, 2.2), _q("09:30", 2.0, 1.85)])
    assert out["status"] == "ok" and out["close_price"] == 2.0


def test_compare_uses_latest_verifiable_of_sealed_and_published():
    """NBA 發佈時間（ref.published_at）晚過封存時間就用發佈；冇時區嗰個唔算（舊版兩樣都唔睇 → ok）。"""
    seal = {**SEAL, "sealed_at": "2026-12-29T09:01:00+00:00", "ref": {"published_at": "2026-12-29T09:05:00+00:00"}}
    assert C.compare(seal, [_q("09:03", 1.7, 2.2)])["status"] == "unmatched"
    naive = {**SEAL, "sealed_at": "2026-12-29T09:01:00+00:00", "ref": {"published_at": "2026-12-29T09:05:00"}}
    assert C.compare(naive, [_q("09:03", 1.7, 2.2)])["status"] == "ok"


def test_compare_without_bet_time_is_unverified():
    """欠出單時間：唔可以退返用 quoted_at（舊版照計 → ok）。"""
    seal = {k: v for k, v in SEAL.items() if k != "sealed_at"}
    out = C.compare(seal, [_q("09:30", 1.9, 1.95)])
    assert out["status"] == "unmatched" and out["cutoff_unverified"] is True and "未核實" in out["reason"]
    assert C.summarize([out])["ok"] == 0


def test_evaluate_three_domains_skip_quote_before_bet_time(tmp_path, monkeypatch):
    """三個旺財同一口徑：09:00 報價、09:05 出單，09:02 嘅價唔當收市（舊版三個都會 ok）。"""
    monkeypatch.setattr(C, '_nba_availability_folders', lambda day: [])
    at = "2026-12-29T09:05:00Z"
    ref = {'game_tag': 'G', 'player': 'P', 'market': 'pts'}
    S.seal('nba', DAY, [_bet(ref=ref)], sealed_at=at, root=tmp_path)
    row = {'row_type': 'price_obs', 'price_source': 'ou_two_way', **ref, 'price': 1.7,
           'complement_price': 2.2, 'ou_line': 24.5, 'captured_at': '2026-12-29T09:02:00Z'}
    (tmp_path / f'{DAY}.jsonl').write_text(json.dumps(row) + '\n')
    assert C.evaluate('nba', DAY, nba_ledger=tmp_path, root=tmp_path)['results']['b1']['status'] == 'unmatched'

    db = _tennis_db(tmp_path / 't.db', preclose=[('Win', 'Yes', None, 1.7, '2026-12-29T09:02:00Z', 1)])
    with sqlite3.connect(db) as conn:
        conn.execute('CREATE TABLE matches (id INTEGER, start_time_utc TEXT)')
        conn.execute("INSERT INTO matches VALUES (7, '2026-12-29T10:00:00Z')")
    S.seal('tennis', DAY, [_bet(ref={'match_id': 7, 'feed_market_name': 'Win', 'feed_selection_name': 'Yes'},
                                line=None)], sealed_at=at, root=tmp_path)
    assert C.evaluate('tennis', DAY, tennis_db=db, root=tmp_path)['results']['b1']['status'] == 'unmatched'

    folder = tmp_path / 'au'
    folder.mkdir()
    (folder / 'odds_history.json').write_text(json.dumps({"3": {"2026-12-29T20:02:00|refresh": {"5": [6.0, 2.0]}}}))
    S.seal('au', DAY, [_bet(ref={'folder': str(folder), 'race': 3, 'number': 5}, line=None, side='place')],
           sealed_at=at, root=tmp_path)
    assert C.evaluate('au', DAY, root=tmp_path)['results']['b1']['status'] == 'unmatched'


def test_compare_one_sided_has_no_fair_value():
    out = C.compare({**SEAL, "line": None}, [_q("09:50", 2.0, None, line=None)])
    assert out["status"] == "ok" and out["two_sided"] is False and "clv_fair" not in out


def test_summarize_counts_each_status_separately():
    rows = [C.compare(SEAL, [_q("09:55", 1.9, 1.95)]), C.compare(SEAL, [_q("09:55", 1.5, 1.5)]),
            C.compare(SEAL, [_q("10:30", 1.9, 1.9)]), C.compare(SEAL, [])]
    s = C.summarize(rows)
    assert (s["ok"], s["too_wide"], s["after_start"], s["unmatched"], s["n"]) == (1, 1, 1, 1, 4)
    assert s["within_10_min"] == 1 and s["beat_close"] == 1


def test_nba_reader_and_evaluate_with_withdrawn_note(tmp_path):
    seal_root = tmp_path / "seals"
    ref = {"game_tag": "LAL_BOS", "player": "P", "market": "points"}
    S.seal("nba", DAY, [_bet("a", ref=ref, side="under"), _bet("b", ref={**ref, "player": "Q"})],
           sealed_at=SEALED, root=seal_root)
    S.note("nba", DAY, "b", "withdrawn", "收咗盤", root=seal_root)
    ledger = tmp_path / "ledger"
    ledger.mkdir()
    rows = [{"row_type": "price_obs", "price_source": "ou_two_way", **ref, "ou_line": 24.5,
             "price": 1.8, "complement_price": 2.0, "captured_at": "2026-12-29T09:52:00+00:00"},
            {"row_type": "price_obs", "price_source": "milestone_one_sided", **ref, "line": 25,
             "price": 1.1, "captured_at": "2026-12-29T09:53:00+00:00"}]
    (ledger / f"{DAY}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows) + "壞行\n")
    report = C.evaluate("nba", DAY, nba_ledger=ledger, root=seal_root)
    a, b = report["results"]["a"], report["results"]["b"]
    assert a["status"] == "ok" and a["close_price"] == 2.0          # under 邊用 complement
    assert b["status"] == "unmatched" and "withdrawn：收咗盤" in b["reason"]


_TENNIS_COLS = "match_id, market_name, selection_name, selection_side, line, odds, fetched_at, raw_response_id, source_provider, bookmaker"


def _tennis_db(path, market=(), preclose=()):
    """rows = (market_name, selection_name, line, odds, fetched_at, raw_response_id)；match_id 一律 7。"""
    conn = sqlite3.connect(path)
    for table, rows in (("market_odds_snapshots", market), ("preclose_market_odds_snapshots", preclose)):
        conn.execute(f"CREATE TABLE {table} ({_TENNIS_COLS})")
        conn.executemany(f"INSERT INTO {table} VALUES (?,?,?,?,?,?,?,?,?,?)",
                         [(7, *r[:2], {"A": "player_a", "B": "player_b"}.get(r[1].split(" ")[0]), *r[2:],
                           "sportsbet_scrape", "sportsbet") for r in rows])
    conn.commit()
    conn.close()
    return path


def test_tennis_reader_is_read_only(tmp_path):
    db = _tennis_db(tmp_path / "t.db",
                    market=[("Win A Set", "Yes", None, 2.1, "2026-12-29T08:00:00Z", 1)],
                    preclose=[("Win A Set", "Yes", None, 1.95, "2026-12-29T09:55:00Z", 2),
                              ("Win A Set", "No", None, 1.85, "2026-12-29T09:55:00Z", 2)])
    before = db.read_bytes()
    seal = {**SEAL, "line": None, "ref": {"match_id": 7, "market_key": "player_win_a_set",
                                          "feed_market_name": "Win A Set", "feed_selection_name": "Yes"}}
    out = C.compare(seal, C.tennis_quotes(db, seal))
    assert out["status"] == "ok" and out["close_price"] == 1.95 and out["two_sided"]
    assert db.read_bytes() == before
    with pytest.raises(sqlite3.OperationalError):          # 讀唔到唔會靜靜開一個新 DB
        C.tennis_quotes(tmp_path / "missing.db", seal)


@pytest.mark.parametrize("market_key", ["player_game_handicap_3.5", "player_first_set_game_handicap_1.5",
                                        "player_set_handicap_1.5"])
def test_tennis_handicap_pairs_opposite_line_and_too_wide_applies(tmp_path, market_key):
    """讓盤兩邊 line 相反（-1.5 對 +1.5）：要搵到對邊計 clv_fair，過闊水位檢查要生效。"""
    ref = {"match_id": 7, "market_key": market_key, "feed_market_name": "H", "feed_selection_name": "A (-1.5)"}
    seal = {**SEAL, "line": -1.5, "ref": ref}
    ok_db = _tennis_db(tmp_path / "ok.db", preclose=[
        ("H", "A (-1.5)", -1.5, 1.9, "2026-12-29T09:55:00Z", 5),
        ("H", "B (+1.5)", 1.5, 1.95, "2026-12-29T09:55:00Z", 5),
        ("H", "A (+1.5)", 1.5, 1.2, "2026-12-29T09:55:00Z", 5),        # 盤數讓盤真有：同一位球員嘅相反盤
        ("H", "B (-1.5)", -1.5, 9.0, "2026-12-29T09:55:00Z", 5)])     # 同 line 嘅另一選項唔係對邊
    out = C.compare(seal, C.tennis_quotes(ok_db, seal))
    assert out["status"] == "ok" and out["two_sided"]
    assert out["clv_fair"] == pytest.approx(2.1 * (1 / 1.9) / (1 / 1.9 + 1 / 1.95) - 1)
    wide_db = _tennis_db(tmp_path / "wide.db", preclose=[
        ("H", "A (-1.5)", -1.5, 1.5, "2026-12-29T09:55:00Z", 6),
        ("H", "B (+1.5)", 1.5, 1.5, "2026-12-29T09:55:00Z", 6)])
    assert C.compare(seal, C.tennis_quotes(wide_db, seal))["status"] == "too_wide"


def test_tennis_total_uses_same_line_and_pairs_within_fetch_batch(tmp_path):
    ref = {"match_id": 7, "market_key": "player_total_games_10.5", "feed_market_name": "T",
           "feed_selection_name": "Over"}
    seal = {**SEAL, "line": 10.5, "ref": ref}
    db = _tennis_db(tmp_path / "t.db", market=[
        ("T", "Over", 10.5, 1.9, "2026-12-29T09:55:00Z", 8),
        ("T", "Under", 10.5, 1.95, "2026-12-29T09:55:00Z", 8),
        ("T", "Under", 10.5, 1.2, "2026-12-29T09:55:00Z", 9)])         # 同一刻另一批次：唔准撈埋
    quotes = C.tennis_quotes(db, seal)
    assert [q["other"] for q in quotes] == [1.95]
    out = C.compare(seal, quotes)
    assert out["status"] == "ok" and out["two_sided"]


def test_au_reader_uses_place_price_sydney_time(tmp_path):
    (tmp_path / "odds_history.json").write_text(json.dumps({"3": {
        "2026-12-29T19:30:00|morning-refresh": {"5": [6.0, 2.4]},
        "2026-12-29T20:55:00|late": {"5": [5.0, 2.2]}}}))
    seal = {"price": 2.4, "quoted_at": "2026-12-29T19:30:00+11:00", "sealed_at": "2026-12-29T19:30:00+11:00",
            "start": "2026-12-29T21:00:00+11:00",
            "line": None, "ref": {"folder": str(tmp_path), "race": 3, "number": 5}}
    out = C.compare(seal, C.au_quotes(seal))
    assert out["status"] == "ok" and out["close_price"] == 2.2 and out["minutes_before_start"] == 5.0


def test_au_reader_falls_back_to_archive_and_skips_outside_field(tmp_path):
    """晚更 archive_meeting 搬咗去 Archive/<場次>；入錯場快照（馬號唔喺出賽名單）唔當收市價。"""
    name = "2026-12-29 Randwick Race 1-3"
    archived = tmp_path / "Archive" / name
    archived.mkdir(parents=True)
    (archived / "Randwick Race 3 Racecard.md").write_text("".join(f"{i}. Horse {i} ({i})\n" for i in range(1, 6)))
    (archived / "odds_history.json").write_text(json.dumps({"3": {
        "2026-12-29T19:30:00|morning-refresh": {str(i): [6.0, 2.4] for i in range(1, 6)},
        "2026-12-29T20:50:00|late": {str(i): [5.0, 2.2] for i in range(1, 6)},
        "2026-12-29T20:55:00|late": {str(i): [3.0, 1.5] for i in range(5, 12)}}}))   # 錯場：6–11 唔喺名單
    seal = {"price": 2.4, "quoted_at": "2026-12-29T19:30:00+11:00", "sealed_at": "2026-12-29T19:30:00+11:00",
            "start": "2026-12-29T21:00:00+11:00",
            "line": None, "ref": {"folder": str(tmp_path / name), "meeting": name, "race": 3, "number": 5}}
    out = C.compare(seal, C.au_quotes(seal))
    assert out["status"] == "ok" and out["close_price"] == 2.2 and out["minutes_before_start"] == 10.0


def test_board_row_is_paper_diagnostic_without_verdict():
    row = C.board_row("nba", C.summarize([C.compare(SEAL, [_q("09:55", 1.9, 1.95)])]))
    assert row["status"] == "collecting" and row["minimum"] is None and "verdict" not in row
    assert "紙上診斷" in row["label"] and row["key"].startswith("clv_diag:")


def test_nba_withdrawal_after_last_quote_invalidates_close(tmp_path):
    S.seal('nba', DAY, [_bet(ref={'game_tag': 'G', 'player': 'P', 'market': 'pts'})], sealed_at='2026-12-29T09:01:00Z', root=tmp_path)
    S.note('nba', DAY, 'b1', 'withdrawn', '停盤', at='2026-12-29T09:50:00Z', root=tmp_path)
    row = {'row_type':'price_obs', 'price_source':'ou_two_way', 'game_tag':'G', 'player':'P', 'market':'pts', 'price':1.9, 'complement_price':1.9, 'ou_line':24.5, 'captured_at':'2026-12-29T09:30:00Z'}
    (tmp_path / f'{DAY}.jsonl').write_text(json.dumps(row)+'\n')
    assert C.evaluate('nba', DAY, nba_ledger=tmp_path, root=tmp_path)['results']['b1']['status'] == 'unmatched'


def test_nba_later_valid_quote_restores_close_and_invalid_flags_are_ignored(tmp_path):
    ref = {'game_tag': 'G', 'player': 'P', 'market': 'pts'}
    S.seal('nba', DAY, [_bet(ref=ref)], sealed_at='2026-12-29T09:01:00Z', root=tmp_path)
    S.note('nba', DAY, 'b1', 'line_moved', '轉線', at='2026-12-29T09:30:00Z', root=tmp_path)
    row = {'row_type': 'price_obs', 'price_source': 'ou_two_way', **ref, 'price': 1.9,
           'complement_price': 1.9, 'ou_line': 24.5, 'captured_at': '2026-12-29T09:40:00Z'}
    path = tmp_path / f'{DAY}.jsonl'
    path.write_text(json.dumps(row) + '\n' + json.dumps({**row, 'captured_at': '2026-12-29T09:50:00Z', 'late_write': True}) + '\n')
    result = C.evaluate('nba', DAY, nba_ledger=tmp_path, root=tmp_path)['results']['b1']
    assert result['status'] == 'ok' and result['close_at'] == row['captured_at']


def test_tennis_evaluate_uses_updated_start_and_rejects_missing(tmp_path):
    db = _tennis_db(tmp_path / 't.db', preclose=[('Win', 'Yes', None, 1.8, '2026-12-29T10:15:00Z', 1)])
    conn = sqlite3.connect(db)
    conn.execute('CREATE TABLE matches (id INTEGER, start_time_utc TEXT)')
    conn.execute("INSERT INTO matches VALUES (7, '2026-12-29T11:00:00Z')")
    conn.commit()
    conn.close()
    ref = {'match_id': 7, 'feed_market_name': 'Win', 'feed_selection_name': 'Yes'}
    S.seal('tennis', DAY, [_bet(ref=ref, line=None)], sealed_at=SEALED, root=tmp_path)
    assert C.evaluate('tennis', DAY, tennis_db=db, root=tmp_path)['results']['b1']['status'] == 'ok'
    conn = sqlite3.connect(db)
    conn.execute("UPDATE matches SET start_time_utc='2026-12-29T10:00:00Z'")
    conn.commit()
    conn.close()
    assert C.evaluate('tennis', DAY, tennis_db=db, root=tmp_path)['results']['b1']['status'] == 'after_start'
    conn = sqlite3.connect(db)
    conn.execute('DELETE FROM matches')
    conn.commit()
    conn.close()
    assert C.evaluate('tennis', DAY, tennis_db=db, root=tmp_path)['results']['b1']['status'] == 'unmatched'


def test_nba_official_availability_catches_missing_diagnostic_note(tmp_path, monkeypatch):
    folder = tmp_path / 'day'
    folder.mkdir()
    monkeypatch.setattr(C, '_nba_availability_folders', lambda day: [folder])
    ref = {'game_tag': 'G', 'player': 'P', 'market': 'pts'}
    S.seal('nba', DAY, [_bet(ref=ref)], sealed_at=SEALED, root=tmp_path)
    row = {'row_type': 'price_obs', 'price_source': 'ou_two_way', **ref, 'price': 1.9,
           'complement_price': 1.9, 'ou_line': 24.5, 'captured_at': '2026-12-29T09:30:00Z'}
    (tmp_path / f'{DAY}.jsonl').write_text(json.dumps(row) + '\n')
    path = folder / 'Featured_Availability.json'
    path.write_text(json.dumps({'G': {'pick': ['P', 'pts', 24.5, 'over'], 'checks': [
        {'status': 'line_moved', 'at': '2026-12-29T09:50:00Z'}]}}))
    assert C.evaluate('nba', DAY, nba_ledger=tmp_path, root=tmp_path)['results']['b1']['status'] == 'unmatched'
    path.write_text(json.dumps({'G': {'pick': ['other', 'pts', 24.5, 'over'], 'checks': [
        {'status': 'line_moved', 'at': '2026-12-29T09:50:00Z'}]}}))
    assert C.evaluate('nba', DAY, nba_ledger=tmp_path, root=tmp_path)['results']['b1']['status'] == 'ok'


def test_cli_nba_standalone_without_pythonpath(tmp_path):
    import os
    import subprocess
    ref = {'game_tag': 'G', 'player': 'P', 'market': 'pts'}
    S.seal('nba', DAY, [_bet(ref=ref)], root=tmp_path)
    env = {**os.environ, 'WC_BET_PRICE_SEAL_ROOT': str(tmp_path)}
    env.pop('PYTHONPATH', None)
    p = subprocess.run([sys.executable, str(Path(C.__file__)), '--domain', 'nba', '--day', DAY,
                        '--nba-ledger', str(tmp_path)], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert p.returncode == 0, p.stderr


def test_nba_latest_batch_line_changed(tmp_path, monkeypatch):
    monkeypatch.setattr(C, '_nba_availability_folders', lambda day: [])
    ref = {'game_tag': 'G', 'player': 'P', 'market': 'pts'}
    S.seal('nba', DAY, [_bet(ref=ref)], sealed_at=SEALED, root=tmp_path)
    row = {'row_type': 'price_obs', 'price_source': 'ou_two_way', **ref, 'side': 'over',
           'price': 1.9, 'complement_price': 1.9, 'ou_line': 24.5,
           'captured_at': '2026-12-29T09:30:00Z', 'tip_off': '2026-12-29T10:00:00Z'}
    path = tmp_path / f'{DAY}.jsonl'
    path.write_text(json.dumps(row) + '\n' + json.dumps({**row, 'ou_line': 25.5, 'captured_at': '2026-12-29T09:50:00Z'}) + '\n')
    assert C.evaluate('nba', DAY, nba_ledger=tmp_path, root=tmp_path)['results']['b1']['status'] == 'unmatched'
    path.write_text(json.dumps(row) + '\n')
    assert C.evaluate('nba', DAY, nba_ledger=tmp_path, root=tmp_path)['results']['b1']['status'] == 'ok'


def test_tennis_conflicting_start_excluded_from_ten_min(tmp_path):
    db = _tennis_db(tmp_path / 't.db', preclose=[('Win', 'Yes', None, 1.8, '2026-12-29T09:55:00Z', 1)])
    with sqlite3.connect(db) as conn:
        conn.execute('CREATE TABLE matches (id INTEGER, start_time_utc TEXT)')
        conn.execute("INSERT INTO matches VALUES (7, '2026-12-29T10:00:00Z')")
        conn.execute('CREATE TABLE raw_api_responses (id INTEGER, response_json TEXT, endpoint TEXT)')
        conn.execute('INSERT INTO raw_api_responses VALUES (?, ?, ?)', (1, json.dumps({'start_time_utc': '2026-12-29T10:03:00Z'}), '/event-odds-preclose'))
    S.seal('tennis', DAY, [_bet(ref={'match_id': 7, 'feed_market_name': 'Win', 'feed_selection_name': 'Yes'}, line=None)], sealed_at=SEALED, root=tmp_path)
    report = C.evaluate('tennis', DAY, tennis_db=db, root=tmp_path)
    assert report['results']['b1']['cutoff_unverified'] is True
    assert report['summary']['within_10_min'] == 0
    with sqlite3.connect(db) as conn:
        conn.execute('UPDATE raw_api_responses SET response_json=?', (json.dumps({'start_time_utc': '2026-12-29T10:02:00Z'}),))
    assert C.evaluate('tennis', DAY, tennis_db=db, root=tmp_path)['summary']['within_10_min'] == 1


def test_jsonl_partial_line_does_not_swallow_next_write(tmp_path):
    path = tmp_path / 'nba' / f'{DAY}.jsonl'
    path.parent.mkdir()
    path.write_text('{"partial":')
    S.seal('nba', DAY, [_bet()], root=tmp_path)
    assert 'b1' in S.load('nba', DAY, root=tmp_path)[0]
    with path.open('a') as f:
        f.write('{"partial":')
    S.note('nba', DAY, 'b1', 'withdrawn', 'x', root=tmp_path)
    assert len(S.load('nba', DAY, root=tmp_path)[1]) == 1


def test_tennis_live_response_without_quote_checks_identity_and_cutoff(tmp_path):
    db = _tennis_db(tmp_path / 'live.db', preclose=[('Win', 'Yes', None, 1.8, '2026-12-29T09:55:00Z', 1)])
    with sqlite3.connect(db) as conn:
        conn.execute('CREATE TABLE players (id INTEGER, name TEXT)')
        conn.executemany('INSERT INTO players VALUES (?, ?)', [(1, 'Alice Smith'), (2, 'Betty Jones')])
        conn.execute('CREATE TABLE matches (id INTEGER, start_time_utc TEXT, player_a_id INTEGER, player_b_id INTEGER)')
        conn.execute("INSERT INTO matches VALUES (7, '2026-12-29T10:00:00Z', 1, 2)")
        conn.execute('CREATE TABLE raw_api_responses (id INTEGER, response_json TEXT, endpoint TEXT, provider_name TEXT, request_params_json TEXT, fetched_at TEXT)')
        url = 'https://www.sportsbet.com.au/betting/tennis/a/match-123'
        base = {'event_id': '123', 'player_a_name': 'Alice Smith', 'player_b_name': 'Betty Jones', 'start_time_utc': '2026-12-29T10:00:00Z'}
        def add(id, body, fetched):
            conn.execute('INSERT INTO raw_api_responses VALUES (?, ?, ?, ?, ?, ?)', (id, json.dumps(body), '/event-odds-preclose', 'sportsbet', json.dumps({'event_id': url}), fetched))
        add(1, base, '2026-12-29T09:55:00Z')
        add(2, {**base, 'start_time_utc': '2026-12-29T10:03:00Z', 'status': 'LIVE'}, '2026-12-29T09:56:00Z')
        add(3, {**base, 'event_id': '999', 'start_time_utc': '2026-12-29T10:00:00Z'}, '2026-12-29T09:57:00Z')
        add(4, {**base, 'player_b_name': 'Carol Brown'}, '2026-12-29T09:58:00Z')
        add(5, {**base, 'player_b_name': None}, '2026-12-29T09:59:00Z')
    S.seal('tennis', DAY, [_bet(ref={'match_id': 7, 'feed_market_name': 'Win', 'feed_selection_name': 'Yes'}, line=None)],
           sealed_at=SEALED, root=tmp_path)
    report = C.evaluate('tennis', DAY, tennis_db=db, root=tmp_path)
    assert report['results']['b1']['cutoff_unverified'] is True
    assert report['summary']['within_10_min'] == 0
    with sqlite3.connect(db) as conn:
        conn.execute('UPDATE raw_api_responses SET response_json=? WHERE id=2', (json.dumps({**base, 'start_time_utc': '2026-12-29T10:02:00Z'}),))
    assert C.evaluate('tennis', DAY, tennis_db=db, root=tmp_path)['summary']['within_10_min'] == 1
